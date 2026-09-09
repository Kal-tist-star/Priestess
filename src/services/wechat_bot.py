"""微信 iLink Bot 桥接服务

通过腾讯官方 ClawBot/iLink API 将 AI 人设接入个人微信。
使用方式：python run_wechat_bot.py

依赖：微信 8.0.7+，已启用 ClawBot 插件（我 → 设置 → 插件 → ClawBot）
"""

import asyncio
import json
import os
import sys
import uuid
import base64
import struct
import time
import random
import logging
import traceback
from pathlib import Path
from datetime import datetime

import aiohttp
from ..utils.text_cleaner import strip_actions

logging.basicConfig(level=logging.INFO, format="%(asctime)s [WechatBot] %(message)s")
log = logging.getLogger("WechatBot")

ILINK_BASE = "https://ilinkai.weixin.qq.com"
CLIENT_ID_PREFIX = "puresis-wechat"


def _random_uin() -> str:
    """生成随机 X-WECHAT-UIN 头（uint32 → base64）"""
    n = struct.pack(">I", int.from_bytes(os.urandom(4), "little"))
    return base64.b64encode(n).decode()


def _client_id() -> str:
    return f"{CLIENT_ID_PREFIX}-{uuid.uuid4().hex[:8]}"


class TokenExpiredError(Exception):
    """Token过期异常——触发自动续期"""
    pass


class WechatBot:
    """微信 iLink Bot — headless，与桌面端共享 ChatManager"""

    def __init__(self, persona_name: str = "银狼"):
        self.persona_name = persona_name
        self.bot_token: str = ""
        self.bot_id: str = ""
        self.get_updates_buf: str = ""
        self._http: aiohttp.ClientSession | None = None
        self._running = False
        self._chat_manager = None
        self._first_user_id: str = ""
        self._last_user_msg_time: float = 0
        self._token_file = Path(__file__).resolve().parent.parent.parent / "data" / "ilink_token.json"
        self._login_time: float = 0
        # 状态回调：on_status_change(status: str, detail: str)
        # status: "qr_ready", "scanned", "connected", "disconnected", "error", "token_expired"
        self.on_status_change = None
        self._init_chat()

    def _notify(self, status: str, detail: str = ""):
        """通知状态变更（供 GUI 消费）"""
        log.info(f"[状态] {status}: {detail}")
        if self.on_status_change:
            try:
                self.on_status_change(status, detail)
            except Exception:
                pass

    # ── ChatManager 初始化 ──────────────────────────────

    def _init_chat(self):
        """初始化 ChatManager（与桌面端共享数据库）"""
        from ..models.config import ConfigManager
        from ..models.persona import PersonaManager
        from ..core.api_client import APIClient
        from ..core.chat_manager import ChatManager

        self._config = ConfigManager()
        self._persona_mgr = PersonaManager()
        self._api_client = APIClient(self._config)
        self._chat_manager = ChatManager(
            api_client=self._api_client,
            persona_manager=self._persona_mgr,
            config_manager=self._config,
        )
        self._chat_manager.switch_persona(self.persona_name)
        log.info(f"ChatManager 已就绪，当前人设: {self.persona_name}")

    def _reload_session(self):
        """从 SQLite 重新加载当前会话，同步 PC 端写入的新消息

        每次微信收到消息时调用，用数据库版本完全替换内存版本。
        这是实现 PC/微信双端同步的核心机制。
        """
        if not self._chat_manager.current_session:
            return
        try:
            session_id = self._chat_manager.current_session.id
            db_session = self._chat_manager.storage.load_session(session_id)
            if not db_session:
                return

            # 直接用数据库版本替换内存版本（完全同步）
            mem_count = len(self._chat_manager.current_session.messages)
            db_count = len(db_session.messages)

            if db_count != mem_count:
                diff = db_count - mem_count
                self._chat_manager.current_session = db_session
                if diff > 0:
                    log.info(f"[Sync] 从数据库同步了 {diff} 条新消息（PC端写入）")
                elif diff < 0:
                    log.info(f"[Sync] 微信端比数据库多 {abs(diff)} 条消息（已持久化）")
            else:
                # 消息数相同但仍替换，确保内容一致
                self._chat_manager.current_session = db_session

        except Exception as e:
            log.warning(f"同步会话失败: {e}")

    # ── HTTP 工具 ───────────────────────────────────────

    def _headers(self, auth: bool = True) -> dict:
        h = {
            "Content-Type": "application/json",
            "X-WECHAT-UIN": _random_uin(),
        }
        if auth and self.bot_token:
            h["AuthorizationType"] = "ilink_bot_token"
            h["Authorization"] = f"Bearer {self.bot_token}"
        return h

    async def _post(self, path: str, data: dict, auth: bool = True) -> dict:
        url = f"{ILINK_BASE}/{path.lstrip('/')}"
        async with self._http.post(url, json=data, headers=self._headers(auth)) as resp:
            return await self._safe_json(resp)

    async def _get(self, path: str, auth: bool = True) -> dict:
        url = f"{ILINK_BASE}/{path.lstrip('/')}"
        async with self._http.get(url, headers=self._headers(auth)) as resp:
            return await self._safe_json(resp)

    async def _safe_json(self, resp) -> dict:
        """iLink API 返回 application/octet-stream 但内容是 JSON"""
        raw = await resp.read()
        text = raw.decode("utf-8", errors="replace").strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            log.warning(f"非JSON响应: {text[:300]}")
            return {"_text": text}

    # ── Token 持久化 ────────────────────────────────────

    def _save_token(self):
        """保存 token 到文件，重启时自动复用"""
        self._token_file.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "bot_token": self.bot_token,
            "bot_id": self.bot_id,
            "login_time": time.time(),
            "get_updates_buf": self.get_updates_buf,
        }
        with open(self._token_file, "w") as f:
            json.dump(data, f)
        log.info("Token 已保存")

    def _load_token(self) -> bool:
        """加载保存的 token——不过期判断，先加载再说，服务器验证"""
        if not self._token_file.exists():
            return False
        try:
            with open(self._token_file) as f:
                data = json.load(f)
            self.bot_token = data["bot_token"]
            self.bot_id = data.get("bot_id", "")
            self.get_updates_buf = data.get("get_updates_buf", "")
            self._login_time = data.get("login_time", time.time())
            age = time.time() - self._login_time
            log.info(f"加载保存的 Token（{age/3600:.1f}小时前，将尝试复用）")
            return True
        except Exception as e:
            log.warning(f"加载 Token 失败: {e}")
            return False

    async def _validate_token(self) -> bool:
        """验证已加载的 token 是否仍然有效（向服务器发一次请求测试）

        三种结果：
        - 成功（err_code==0 或有 msgs/buf）→ token 有效
        - 服务器返回 token/auth/expired 相关错误 → token 失效
        - 其他错误（网络抖动、限流等）→ 保守认为 token 仍有效，由后续轮询决定
        """
        try:
            body = {"get_updates_buf": ""}
            data = await self._post("/ilink/bot/getupdates", body)
            err_code = data.get("err_code", 0)

            # 成功响应
            if err_code == 0 or "msgs" in data or "get_updates_buf" in data:
                log.info("Token 验证成功")
                return True

            # 检查是否是 token 相关的错误（与 _poll_once 一致）
            err_msg = data.get("err_msg", data.get("_text", str(data)[:200]))
            token_keywords = ['token', 'auth', 'expired', 'login', 'unauthed',
                              'invalid', '过期', '失效', '登录', '授权']
            if any(kw in str(err_msg) for kw in token_keywords):
                log.warning(f"Token 已失效: {err_msg}")
                return False

            # 其他错误（网络问题、限流等）——保守认为 token 仍有效
            log.info(f"Token 验证遇到非认证错误（可能是临时问题），继续使用: {err_msg}")
            return True
        except Exception as e:
            # 网络异常——不因此丢弃 token
            log.info(f"Token 验证网络异常，保守认为有效: {e}")
            return True

    # ── 扫码登录 ────────────────────────────────────────

    async def login(self) -> bool:
        """获取二维码并等待扫码确认——优先复用保存的token（服务器验证）"""
        # 先尝试复用保存的 token
        if self._load_token():
            timeout = aiohttp.ClientTimeout(total=30)
            self._http = aiohttp.ClientSession(timeout=timeout)
            # 验证 token 是否真正有效
            if await self._validate_token():
                self._notify("connected", "Token有效，已自动连接")
                log.info("Token 有效，跳过扫码")
                return True
            else:
                log.info("Token 已失效，重新扫码登录...")
                await self._http.close()
                self._token_file.unlink(missing_ok=True)  # 删除过期token

        return await self._qr_login()

    async def _qr_login(self) -> bool:
        """扫码登录流程"""
        timeout = aiohttp.ClientTimeout(total=30)
        self._http = aiohttp.ClientSession(timeout=timeout)

        # 1. 获取二维码
        data = await self._get("/ilink/bot/get_bot_qrcode?bot_type=3")

        qrcode_id = data.get("qrcode", "")
        qrcode_url = data.get("qrcode_img_content", "")

        if not qrcode_id:
            log.error(f"获取二维码失败: {json.dumps(data, ensure_ascii=False)}")
            return False

        log.info(f"QR ID: {qrcode_id}")
        self._notify("qr_ready", qrcode_url)
        print(f"\n{'='*50}")
        print(f"  请用微信扫描二维码：")
        print(f"  {qrcode_url}")
        print(f"{'='*50}\n")

        # 2. 轮询扫码状态
        for i in range(120):
            await asyncio.sleep(2)
            try:
                status_data = await self._get(
                    f"/ilink/bot/get_qrcode_status?qrcode={qrcode_id}"
                )
                st = status_data.get("status", "")
                log.info(f"扫码状态: {st}")

                if st == "confirmed":
                    self.bot_token = status_data.get("bot_token", "")
                    self.bot_id = status_data.get("bot_id", qrcode_id)
                    self._login_time = time.time()
                    self._save_token()
                    self._notify("connected", "扫码成功，已连接")
                    log.info("扫码成功！Token已保存，24小时内重启无需重扫")
                    return True
                elif st == "scanned":
                    self._notify("scanned", "已扫描，请在手机上确认")
                    print("  已扫描，请在手机上确认...")
                elif st == "expired":
                    log.warning("二维码已过期，重新获取...")
                    return False  # 上层重试
                elif st == "waiting":
                    if i == 0:
                        print("  等待扫码...")
                else:
                    if i % 10 == 0:
                        log.info(f"未知状态: {st}")

            except Exception as e:
                log.warning(f"轮询异常: {e}")

        log.error("扫码超时")
        return False

    # ── 消息循环 ────────────────────────────────────────

    async def _renew_loop(self):
        """Token续期——检测即将过期时主动发起，在微信里点一下就能续"""
        await asyncio.sleep(20 * 3600)  # 20小时后开始检查
        while self._running:
            log.info("检查Token是否需要续期...")
            try:
                # 先试当前token是否还有效
                if not await self._validate_token():
                    log.info("Token已失效，开始续期流程...")
                    await self._do_renew()
                else:
                    log.info("Token仍然有效，继续观察")
            except Exception as e:
                log.error(f"续期检查失败: {e}")
            await asyncio.sleep(4 * 3600)  # 每4小时检查一次

    async def _do_renew(self):
        """执行续期：获取新二维码 → 通知用户 → 等用户确认 → 保存新token

        通知途径按优先级：
        1. 发到微信（token可能已失效，此方法可能失败）
        2. 打印到控制台
        3. 写到 renew_qr.txt 文件
        """
        try:
            data = await self._get("/ilink/bot/get_bot_qrcode?bot_type=3", auth=False)
            qrcode_id = data.get("qrcode", "")
            qrcode_url = data.get("qrcode_img_content", "")

            if not qrcode_id or not qrcode_url:
                log.error(f"续期：获取二维码失败")
                return

            # 多渠道通知用户
            renew_msg = f"Token过期了，点这个链接重新授权续期：\n{qrcode_url}"
            print(f"\n{'='*50}")
            print(f"  Token已过期！请用微信打开以下链接续期：")
            print(f"  {qrcode_url}")
            print(f"{'='*50}\n")

            # 写文件备份（控制台看不到时从这里找）
            qr_file = Path(__file__).resolve().parent.parent.parent / "data" / "renew_qr.txt"
            qr_file.parent.mkdir(parents=True, exist_ok=True)
            qr_file.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n{qrcode_url}\n",
                               encoding="utf-8")
            log.info(f"续期链接已写入: {qr_file}")

            # 尝试发微信（token未完全失效时能收到）
            if self._first_user_id:
                try:
                    await self._send_message_to_user(
                        self._first_user_id, renew_msg
                    )
                    log.info("续期链接已发送到微信")
                except Exception:
                    log.info("无法发送微信消息（token可能已失效）")

            # 轮询等待用户确认（最多等10分钟）
            for i in range(120):
                await asyncio.sleep(5)
                try:
                    status_data = await self._get(
                        f"/ilink/bot/get_qrcode_status?qrcode={qrcode_id}", auth=False
                    )
                    st = status_data.get("status", "")
                    if st == "confirmed":
                        new_token = status_data.get("bot_token", "")
                        new_bot_id = status_data.get("bot_id", qrcode_id)
                        if new_token:
                            self.bot_token = new_token
                            self.bot_id = new_bot_id
                            self._login_time = time.time()
                            self._save_token()
                            log.info("续期成功！新Token已保存")
                            print("  续期成功！")
                            # 清理续期文件
                            qr_file.unlink(missing_ok=True)
                            if self._first_user_id:
                                try:
                                    await self._send_message_to_user(
                                        self._first_user_id, "续期成功~"
                                    )
                                except Exception:
                                    pass
                        return
                    elif st == "scanned":
                        log.info("续期二维码已扫描，等待确认...")
                        if i % 12 == 0:  # 每60秒提醒一次
                            print("  已扫描，请在手机上确认...")
                    elif st == "expired":
                        log.warning("续期二维码已过期")
                        print("  续期二维码已过期，将重新获取...")
                        return
                except Exception:
                    pass
            log.warning("续期等待超时")
            print("  续期等待超时（10分钟），请重新启动bot")
        except Exception as e:
            log.error(f"续期流程失败: {e}")

    async def run(self):
        """主循环：登录 → 长轮询 → 回复"""
        # 单实例锁——端口检测比进程检测更可靠
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", 8765))
            s.close()
        except OSError:
            msg = "已有微信桥接在运行(端口8765占用)"
            log.error(msg)
            self._notify("error", msg)
            print(f"\n!!! {msg}")
            return

        # 重试登录直到成功
        while not await self.login():
            log.info("3秒后重试登录...")
            await asyncio.sleep(3)

        # 启动自动续期（22小时后开始）
        self._renew_task = asyncio.create_task(self._renew_loop())

        # 启动同步服务器（后台线程，供桌面端推送/拉取数据）
        import threading, importlib.util, pathlib
        _sync_file = pathlib.Path(__file__).resolve().parent.parent.parent / "scripts" / "sync_server.py"
        def _start_sync_server():
            import sys
            spec = importlib.util.spec_from_file_location("puresis_sync_server", _sync_file)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["puresis_sync_server"] = mod
            spec.loader.exec_module(mod)
            mod.run_sync_server(8765)
        threading.Thread(target=_start_sync_server, daemon=True, name="sync-server").start()
        log.info("数据同步服务已启动: 127.0.0.1:8765")

        self._running = True
        self._last_poll = time.time()
        self._last_user_msg_time = time.time()
        self._notify("connected", f"已连接，人设: {self.persona_name}")
        log.info(f"开始监听微信消息 (人设: {self.persona_name})")

        # 启动主动聊天（后台 asyncio task，在收到第一条消息后才知道发给谁）
        async def _start_proactive():
            # 等待收到第一条用户消息
            for _ in range(600):  # 最多等20分钟
                if self._first_user_id:
                    break
                await asyncio.sleep(2)
            if self._first_user_id:
                await self._proactive_loop(self._first_user_id)

        proactive_task = asyncio.create_task(_start_proactive())

        _consecutive_errors = 0
        _max_consecutive_errors = 10
        try:
            while self._running:
                try:
                    await self._poll_once()
                    _consecutive_errors = 0  # 成功则重置
                except asyncio.CancelledError:
                    break
                except TokenExpiredError:
                    log.warning("Token过期，尝试自动续期...")
                    await self._do_renew()
                    await asyncio.sleep(2)
                except Exception:
                    _consecutive_errors += 1
                    # 指数退避：5s, 10s, 20s, 40s... 最大120s
                    backoff = min(5 * (2 ** (_consecutive_errors - 1)), 120)
                    log.error(f"轮询异常 (连续第{_consecutive_errors}次, {backoff}s后重试): {traceback.format_exc()}")
                    if _consecutive_errors >= _max_consecutive_errors:
                        self._notify("error", f"连续{_consecutive_errors}次失败，已停止重连")
                        log.error("连续错误次数过多，停止轮询")
                        break
                    await asyncio.sleep(backoff)
        finally:
            proactive_task.cancel()
            await self._http.close()

    async def _poll_once(self):
        """一次长轮询——检测到token过期时自动续期"""
        body = {"get_updates_buf": self.get_updates_buf}
        data = await self._post("/ilink/bot/getupdates", body)

        # 检测token过期
        if data.get("_text") or data.get("err_code", 0) != 0:
            err_msg = data.get("err_msg", data.get("_text", str(data)[:200]))
            if any(kw in str(err_msg) for kw in ['token', 'auth', 'expired', 'login', 'unauthed',
                                                  'invalid', '过期', '失效', '登录', '授权']):
                self._notify("token_expired", str(err_msg))
                log.warning(f"检测到Token过期: {err_msg}")
                raise TokenExpiredError(str(err_msg))

        # 更新游标
        new_buf = data.get("get_updates_buf", "")
        if new_buf:
            self.get_updates_buf = new_buf

        msgs = data.get("msgs", [])
        if not msgs:
            return

        for msg in msgs:
            await self._handle_message(msg)

    async def _handle_message(self, msg: dict):
        """处理一条微信消息"""
        msg_type = msg.get("message_type", 0)

        from_user = msg.get("from_user_id", "")
        context_token = msg.get("context_token", "")
        items = msg.get("item_list", [])

        # 记录用户ID和最后消息时间（用于主动聊天）
        if from_user and not self._first_user_id:
            self._first_user_id = from_user
        self._last_user_msg_time = time.time()

        if msg_type == 1:  # 文本
            text = ""
            for item in items:
                if item.get("type") == 1:
                    text = item.get("text_item", {}).get("text", "")
                    break
            if text and text.strip():
                log.info(f"收到: {text[:100]}")
                reply = await self._generate_reply(text.strip())
                if reply:
                    await self._send_reply(from_user, reply, context_token)
                    asyncio.create_task(self._check_reminder(from_user, text.strip(), reply))

        elif msg_type == 3:  # 图片
            await self._handle_image(from_user, context_token, items)

    # ── AI 回复生成 ─────────────────────────────────────

    async def _generate_reply(self, text: str) -> str:
        """通过 ChatManager 生成回复（共享桌面端数据库）"""
        try:
            # 从 SQLite 重新加载会话，同步 PC 端写入的新消息
            self._reload_session()

            self._chat_manager.add_user_message(text)
            response = await self._chat_manager.get_ai_response()
            if response and response.content:
                # 沉默决策：不回复时不发送消息给用户
                if response.metadata and response.metadata.get("silence"):
                    return ""
                # 强制保存会话到数据库（确保 PC 端能读到）
                if self._chat_manager.current_session:
                    self._chat_manager.storage.save_session(self._chat_manager.current_session)
                return strip_actions(response.content)
        except Exception:
            log.error(f"AI 回复失败: {traceback.format_exc()}")
            return self._fallback_reply()
        return ""

    def _fallback_reply(self) -> str:
        """人设特定的兜底回复"""
        fbs = {
            "银狼": "啧，信号拉了……等一下",
            "普瑞赛斯": "信号有些不稳，请稍候。",
            "凯尔希": "连接异常，稍等。",
            "流萤": "嗯……信号不太好呢，等一下哦",
        }
        return fbs.get(self.persona_name, "信号不太好，等一下。")

    def _fallback_image(self) -> str:
        """人设特定的识图失败回复"""
        fbs = {
            "银狼": "图收到了，但我这看不清。",
            "普瑞赛斯": "图片收到了，但无法识别。",
            "凯尔希": "无法解析这张图片。",
            "流萤": "嗯……图片看不清呢",
        }
        return fbs.get(self.persona_name, "图收到了，但看不清。")

    # ── 发送回复 ────────────────────────────────────────

    async def _send_reply(self, to_user: str, text: str, context_token: str):
        """通过 iLink API 发送消息（自动去掉动作描写）"""
        text = strip_actions(text)
        body = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user,
                "client_id": _client_id(),
                "message_type": 2,
                "message_state": 2,
                "context_token": context_token,
                "item_list": [
                    {"type": 1, "text_item": {"text": text}}
                ],
            },
            "base_info": {"channel_version": "1.0.2"},
        }

        try:
            result = await self._post("/ilink/bot/sendmessage", body)
            if result.get("ret") != 0:
                log.warning(f"发送异常: {result}")
            else:
                log.info(f"已回复: {text[:60]}")
        except Exception:
            log.error(f"发送失败: {traceback.format_exc()}")

    # ── 识图 ────────────────────────────────────────────

    async def _handle_image(self, from_user: str, context_token: str, items: list):
        """处理图片消息 — 下载 → 识图 → 回复"""
        from ..services.vision_service import describe_image

        # 从 item_list 中提取图片 URL
        img_url = ""
        for item in items:
            if item.get("type") == 3:  # 图片
                img_url = item.get("image_item", {}).get("url", "")
                break

        if not img_url:
            log.warning("收到图片但无URL")
            return

        log.info(f"收到图片: {img_url[:80]}...")

        try:
            # 下载图片
            async with self._http.get(img_url) as resp:
                img_data = await resp.read()

            tmp_dir = Path(os.environ.get("TEMP", "/tmp")) / "puresis_images"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            img_path = tmp_dir / f"wx_img_{int(time.time())}.jpg"
            with open(img_path, "wb") as f:
                f.write(img_data)

            # 识图
            cfg = self._config.config
            desc = describe_image(
                str(img_path),
                claude_api_key=cfg.claude_api_key,
                openai_api_key=cfg.openai_api_key,
            )

            # 清理临时文件
            try:
                img_path.unlink()
            except Exception:
                pass

            if desc:
                log.info(f"识图结果: {desc[:100]}")
                # 把图片描述作为用户消息喂给AI
                self._chat_manager.add_user_message(f"[用户发了一张图片] {desc}")
                reply = await self._chat_manager.get_ai_response()
                if reply and reply.content:
                    await self._send_reply(from_user, reply.content, context_token)
            else:
                await self._send_reply(from_user, self._fallback_image(), context_token)

        except Exception as e:
            log.error(f"识图失败: {traceback.format_exc()}")
            await self._send_reply(from_user, self._fallback_image(), context_token)

    # ── 提醒系统 ─────────────────────────────────────────

    async def _check_reminder(self, from_user: str, user_msg: str, ai_reply: str):
        """检测提醒请求并设置定时器——支持中文数字"""
        import re as _re_r

        _cn_num = {'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10,
                   '半':0.5,'几':5}
        _num_re = r'([\d一二两三四五六七八九十半几]+)'

        def _to_sec(num_str: str, base: int) -> int:
            """将中文或阿拉伯数字转为秒数"""
            n = _cn_num.get(num_str)
            if n is not None:
                return int(n * base)
            try:
                return int(int(num_str) * base)
            except ValueError:
                return 0

        # 检测提醒事件的主题（提醒我XX / 叫我XX / 到时间了做XX）
        _topic_re = r'(?:提醒|叫我|喊我|通知我|叫我|喊我)(?:一下)?(?:我)?(?:去)?(?:做)?(.+?)(?:$|，|。|！|！' + "'" + r'|\s*$)'
        topic = ""
        for txt in [user_msg, ai_reply]:
            m = _re_r.search(_topic_re, txt)
            if m:
                topic = m.group(1).strip()[:30]
                if topic in ('我','你','吧','啊','哦','了','一下','一下我'):
                    topic = ""
                break

        patterns = [
            # X分钟后提醒做某事
            (_num_re + r'\s*分钟后?\s*(?:提醒|叫我|喊我|通知|叫我)',
             lambda m: _to_sec(m.group(1), 60)),
            # 过X分钟提醒
            (r'(?:过|等)' + _num_re + r'\s*分钟\s*(?:提醒|叫我|喊我|通知)',
             lambda m: _to_sec(m.group(1), 60)),
            # X秒后提醒
            (_num_re + r'\s*秒后?\s*(?:提醒|叫我|喊我|通知)',
             lambda m: _to_sec(m.group(1), 1)),
            # X小时后提醒
            (r'(?:过|等)' + _num_re + r'\s*(?:小时|钟头|个?钟)\s*(?:提醒|叫我|喊我|通知)',
             lambda m: _to_sec(m.group(1), 3600)),
            # 半小时后
            (r'半小?时\s*(?:后|以后)\s*(?:提醒|叫我|喊我|通知)?',
             lambda m: 1800),
        ]

        reminder_task = None
        for pat, get_secs in patterns:
            for txt in [user_msg, ai_reply]:
                m = _re_r.search(pat, txt)
                if m:
                    secs = get_secs(m)
                    if 5 <= secs <= 86400:
                        reminder_task = (secs, topic)
                        break
            if reminder_task:
                break

        if not reminder_task:
            return

        secs, topic = reminder_task
        log.info(f"设置提醒: {secs}秒后 ({topic})")

        # 用AI人设确认提醒
        mins = secs // 60
        if mins > 0:
            time_desc = f"{mins}分钟后"
        else:
            time_desc = f"{secs}秒后"
        ack = await self._generate_reminder_ack(time_desc, topic)
        if ack:
            await self._send_message_to_user(from_user, ack)

        await asyncio.sleep(secs)

        if not self._running:
            return

        # 用AI人设触发提醒
        msg = await self._generate_reminder_alert(topic)
        if msg:
            await self._send_message_to_user(from_user, msg)
        log.info(f"提醒已发送: {msg[:60] if msg else 'N/A'}")

    # ── 主动聊天 ─────────────────────────────────────────

    async def _proactive_loop(self, to_user: str):
        """随机间隔主动发起聊天——包含互动问题、每日回顾、里程碑"""
        await asyncio.sleep(300)

        while self._running:
            interval = random.randint(15 * 60, 60 * 60)
            await asyncio.sleep(interval)

            if not self._running:
                break

            if time.time() - self._last_user_msg_time < 300:
                continue

            try:
                msg = None
                hour = datetime.now().hour

                # 晚间每日回顾 (21-23点，每天一次)
                if 21 <= hour <= 23:
                    mem = self._chat_manager._get_memory() if hasattr(self._chat_manager, '_get_memory') else None
                    if mem and mem.should_do_daily_recap(self.persona_name):
                        msg = await self._generate_daily_recap()
                        if msg:
                            mem.mark_daily_recap_done(self.persona_name)

                # 里程碑庆祝
                if not msg:
                    mem = self._chat_manager._get_memory() if hasattr(self._chat_manager, '_get_memory') else None
                    milestone = mem.get_milestone(self.persona_name) if mem else ""
                    if milestone and random.random() < 0.5:  # 50%概率在里程碑时庆祝
                        msg = await self._generate_proactive_greeting(extra_hint=milestone)

                # 30%概率发送互动问题
                if not msg and random.random() < 0.3:
                    msg = await self._generate_interactive_question()

                # 默认：普通主动问候
                if not msg:
                    msg = await self._generate_proactive_greeting()

                if msg:
                    await self._send_message_to_user(to_user, msg)
                    log.info(f"主动聊天: {msg[:60]}")
            except Exception:
                log.error(f"主动聊天失败: {traceback.format_exc()}")

    async def _generate_proactive_greeting(self, extra_hint: str = "") -> str:
        """生成主动开场白——基于时间和记忆"""
        hour = datetime.now().hour
        if 6 <= hour < 9:
            hint = "现在是早上"
        elif 9 <= hour < 12:
            hint = "现在是上午"
        elif 12 <= hour < 14:
            hint = "现在是中午"
        elif 14 <= hour < 18:
            hint = "现在是下午"
        elif 18 <= hour < 22:
            hint = "现在是晚上"
        elif 22 <= hour < 24:
            hint = "现在是很晚的深夜了"
        else:
            hint = "现在是凌晨"

        persona_name = self.persona_name
        mem = self._chat_manager._get_memory() if hasattr(self._chat_manager, '_get_memory') else None
        mem_ctx = ""
        if mem:
            insights = mem.get_ai_insights(persona_name)
            if insights:
                mem_ctx = "你最近对他的印象：" + "; ".join(i['text'] for i in insights[-3:])
            if len(mem_ctx) > 200:
                mem_ctx = mem_ctx[:200]

        try:
            persona = self._persona_mgr.get_persona(persona_name)
            if not persona:
                return ""

            import copy
            p = copy.copy(persona)
            p.system_prompt = (
                f"{persona.system_prompt}\n\n"
                f"{hint}。你突然想找聊天伙伴说句话。"
                f"根据你对他的了解和现在的时间，发一条自然的主动消息。"
                f"必须短，不超过30字。像朋友突然想起对方就随手发一条。"
            )

            msg_content = f"现在是{hint}。"
            if mem_ctx:
                msg_content += f"\n{mem_ctx}"
            if extra_hint:
                msg_content += f"\n{extra_hint}"
            msg_content += "\n\n用你的语气发一条主动消息，不超过30字。"

            response = await self._api_client.chat(
                messages=[{"role": "user", "content": msg_content}],
                persona=p,
            )
            return response.strip() if response else ""
        except Exception:
            return ""

    async def _generate_daily_recap(self) -> str:
        """生成每日回顾——像朋友一起反思今天聊了什么"""
        try:
            persona = self._persona_mgr.get_persona(self.persona_name)
            if not persona:
                return ""

            exchanges = self._chat_manager.storage.get_all_messages_for_learning(self.persona_name, limit=30)
            if len(exchanges) < 3:
                return ""

            recent = exchanges[-15:]
            convo = "\n".join(f"他: {e['user'][:120]}\n你: {e['ai'][:120]}" for e in recent)

            import copy
            p = copy.copy(persona)
            p.system_prompt = (
                f"{persona.system_prompt}\n\n现在是一天快结束的时候。看看今天和朋友的聊天记录，"
                "用你的语气发一条简短的消息。可以是一个小总结、一个晚上的祝福、"
                "或者提一下今天聊过的有趣的事。不超过40字。自然一点。"
            )

            response = await self._api_client.chat(
                messages=[{"role": "user", "content": f"今天的聊天记录：\n{convo}\n\n发一条晚间消息。"}],
                persona=p,
            )
            return response.strip()[:60] if response else ""
        except Exception:
            return ""

    async def _generate_interactive_question(self) -> str:
        """生成互动问题——偶尔问用户一个有趣的问题促进互动"""
        questions = [
            "如果今天可以重来一次，你会改变什么？",
            "最近有没有一首歌/一部剧让你上头？",
            "如果你能瞬间学会一个技能，会学什么？",
            "今天有没有什么事让你特别想吐槽的？",
            "如果明天是世界末日，你今天会干嘛？",
            "你觉得自己现在最缺的是什么——时间、钱、还是精力？",
            "最近一次笑得停不下来是因为什么？",
            "如果给你一天完全不用负责任的自由，你会做什么？",
        ]
        try:
            persona = self._persona_mgr.get_persona(self.persona_name)
            if not persona:
                return ""

            q = random.choice(questions)
            import copy
            p = copy.copy(persona)
            p.system_prompt = (
                f"{persona.system_prompt}\n\n你想和聊天伙伴互动一下。"
                f"用你的语气，自然地抛出这个话题：{q}"
                "不要直接复制问题，要用你自己的话表达。不超过30字。"
            )

            response = await self._api_client.chat(
                messages=[{"role": "user", "content": f"用你的语气，自然地聊这个话题：{q}"}],
                persona=p,
            )
            return response.strip()[:60] if response else ""
        except Exception:
            return ""

    async def _generate_reminder_ack(self, time_desc: str, topic: str) -> str:
        """用AI人设确认提醒——而不是硬编码的好"""
        try:
            persona = self._persona_mgr.get_persona(self.persona_name)
            if not persona:
                return f"好，{time_desc}叫你"
            topic_info = f"，内容是「{topic}」" if topic else ""
            import copy
            p = copy.copy(persona)
            p.system_prompt = persona.system_prompt + f"\n\n有人让你{time_desc}提醒他{topic_info}。用你的语气回一句确认。不超过20字。"
            response = await self._api_client.chat(
                messages=[{"role": "user", "content": f"你答应{time_desc}提醒我{topic_info}，用你的语气确认一下。"}],
                persona=p,
            )
            return response.strip()[:50] if response else f"行，{time_desc}叫你"
        except Exception:
            return f"行，{time_desc}叫你"

    async def _generate_reminder_alert(self, topic: str) -> str:
        """用AI人设触发提醒——符合角色的提醒方式"""
        try:
            persona = self._persona_mgr.get_persona(self.persona_name)
            if not persona:
                return f"⏰ 时间到了！「{topic}」" if topic else "⏰ 时间到了！"
            topic_info = f"「{topic}」" if topic else "该做的事"
            import copy
            p = copy.copy(persona)
            p.system_prompt = persona.system_prompt + f"\n\n你之前答应提醒朋友{topic_info}。现在时间到了。用你的语气提醒他。不超过30字。自然一点。"
            response = await self._api_client.chat(
                messages=[{"role": "user", "content": f"时间到了，提醒我{topic_info}。用你的语气。"}],
                persona=p,
            )
            return response.strip()[:50] if response else f"⏰ 时间到了！{topic_info}"
        except Exception:
            return f"⏰ 时间到了！{topic_info}"

    async def _send_message_to_user(self, to_user: str, text: str):
        text = strip_actions(text)
        body = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user,
                "client_id": _client_id(),
                "message_type": 2,
                "message_state": 2,
                "context_token": "",
                "item_list": [
                    {"type": 1, "text_item": {"text": text}}
                ],
            },
            "base_info": {"channel_version": "1.0.2"},
        }
        try:
            await self._post("/ilink/bot/sendmessage", body)
        except Exception as e:
            log.error(f"发送主动消息失败: {e}")

    # ── 控制 ────────────────────────────────────────────

    def stop(self):
        """停止桥接——保留 token，下次启动自动复用"""
        self._running = False
        self._notify("disconnected", "已断开连接")
        log.info("WechatBot 已停止（token 已保留）")

    def revoke(self):
        """主动退出登录——清除 token，下次需要重新扫码"""
        self._running = False
        try:
            self._token_file.unlink(missing_ok=True)
        except Exception:
            pass
        self.bot_token = ""
        self.bot_id = ""
        self._notify("disconnected", "已退出登录，下次需重新扫码")
        log.info("Token 已清除")


# ── 独立启动入口 ────────────────────────────────────────


async def main():
    bot = WechatBot(persona_name="银狼")
    try:
        await bot.run()
    except KeyboardInterrupt:
        log.info("收到中断信号")
        bot.stop()


if __name__ == "__main__":
    asyncio.run(main())
