"""屏幕感知服务 — 轻量级游戏画面监控

通话模式下以低频率、低分辨率抓屏 + OCR，
提取游戏画面关键信息供 AI 上下文注入，不影响游戏性能。
"""

import os
import re
from ..utils.logger import get_logger
from ..utils.path_utils import get_configured_str
logger = get_logger(__name__)
import time
import threading

# 配置 pytesseract 优先使用项目目录下的 Tesseract
def _configure_tesseract():
    """配置 pytesseract 使用项目自带的 Tesseract 二进制和语言包"""
    try:
        import pytesseract
        from ..utils.path_utils import project_root
        base = project_root()
        local_tesseract = base / "tesseract" / "tesseract.exe"
        if local_tesseract.exists():
            pytesseract.pytesseract.tesseract_cmd = str(local_tesseract)
            tessdata_dir = base / "tesseract" / "tessdata"
            if tessdata_dir.is_dir():
                os.environ["TESSDATA_PREFIX"] = str(tessdata_dir)
    except ImportError:
        pass

_configure_tesseract()


class ScreenService:
    """轻量屏幕感知

    设计原则：
    - 抓屏缩小到 1/4 分辨率再做 OCR，降低 CPU 占用
    - 间隔 5 秒，不影响游戏帧率
    - 仅提取关键词，不保留完整 OCR 文本
    - Tesseract 优先使用项目目录下的便携版
    """

    SCENE_KEYWORDS = [
        "敌人", "交火", "开火", "枪声", "遭遇", "接敌", "击杀", "目标",
        "物资", "装备", "补给", "搜刮", "战利品", "箱子", "弹药", "药品",
        "撤离", "撤离点", "直升机", "脱离", "倒计时", "撤退", "安全区",
        "危险", "警告", "辐射", "毒圈", "轰炸", "空袭", "收紧",
        "队友", "掩护", "集合", "分散", "前进",
        # 英文画面（VALORANT/CS2 等外服）—— 2026-09-21 体检补
        "enemy", "kill", "fire", "attack", "defuse", "spike", "round",
        "loot", "gear", "ammo", "armor", "heal", "extract", "extraction",
        "exfil", "safe zone", "retreat", "danger", "warning", "toxic",
        "teammate", "cover", "push", "hold", "plant", "bomb",
    ]

    def __init__(self):
        self.is_running = False
        self.game_active = False
        self.last_ocr_text = ""
        self.matched_keywords: list = []
        self.current_game = "unknown"      # "deltaforce_beacon" 等
        self.battle_status = "idle"
        self._monitor_thread = None
        self._tick = 0
        # 战况突变事件（批次 10「她在观战」）—— proactive 消费
        self.pending_events: list = []     # cap 3, [{type, time}]
        self.last_vision_description = ""  # A 方案: 事件时 VLM 画面理解

    # ---- 生命周期 ----

    def start_monitoring(self):
        if self.is_running:
            return
        self.is_running = True
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def stop_monitoring(self):
        self.is_running = False

    def _monitor_loop(self):
        logger.info("屏幕监控已启动 (5s 间隔)")
        while self.is_running:
            try:
                prev_status = self.battle_status
                prev_kw = set(self.matched_keywords)
                if self._detect_game():
                    if not self.game_active:
                        logger.info(f"检测到游戏: {self.current_game}")
                    self.game_active = True
                    self._capture_and_ocr()
                    self._detect_battle_events(prev_status, prev_kw)
                else:
                    if self.game_active:
                        logger.info("游戏失去焦点")
                    self.game_active = False
            except Exception:
                pass
            time.sleep(5)

    def _detect_battle_events(self, prev_status: str, prev_kw: set):
        """战况突变检测（批次 10「她在观战」）: 状态翻转/撤离/大事件 → pending_events"""
        pushed_any = False
        if self.battle_status != prev_status:
            if self.battle_status == "active":
                self._push_event("combat_start")
            else:
                self._push_event("combat_end")
            pushed_any = True
        kws = set(self.matched_keywords)
        if "撤离" in kws and "撤离" not in prev_kw:
            self._push_event("extraction_available")
            pushed_any = True
        if any(w in self.last_ocr_text for w in ("任务失败", "撤离失败", "阵亡")):
            self._push_event("mission_fail")
            pushed_any = True
        if pushed_any:
            self._capture_vision_understanding()

    def _capture_vision_understanding(self):
        """事件触发视觉理解（A 方案）: 截屏 → 本地 VLM → 中文战况描述。

        监控线程内同步执行(5-15s) —— 事件已捕获, OCR 晚几轮无碍(设计契约);
        零 GPU / n_threads=4 线程让核 / 60s 事件冷却天然限频。
        """
        try:
            if os.environ.get("PURESIS_GAME_VISION", "1") != "1":
                return
            from .game_vision import GameVisionService
            gvs = GameVisionService.instance()
            if not gvs.available():
                return
            import pyautogui
            shot = pyautogui.screenshot()
            desc = gvs.analyze(shot)
            if desc:
                self.last_vision_description = desc
                logger.info(f"视觉理解: {desc[:60]}")
        except Exception:
            pass  # 视觉增强永不弄坏感知主链

    def _push_event(self, event_type: str):
        """事件入队(cap 3, 去重: 同型事件 60s 内不重复)"""
        now = time.time()
        for e in self.pending_events:
            if e["type"] == event_type and now - e["ts"] < 60:
                return
        self.pending_events.append({"type": event_type, "ts": now})
        self.pending_events = self.pending_events[-3:]
        logger.info(f"游戏事件: {event_type}")

    # ---- 游戏检测 ----

    def _detect_game(self) -> bool:
        """进程 + 窗口标题双检测"""
        # 窗口标题
        try:
            import pyautogui
            title = pyautogui.getActiveWindowTitle()
            if title:
                tl = title.lower()
                if any(kw in tl for kw in ("三角洲", "deltaforce", "delta force")):
                    self.current_game = "deltaforce_beacon"
                    return True
                if "game" in tl:
                    return True
        except Exception:
            pass

        # 进程名
        try:
            import psutil
            GAMES = {"df_client.exe", "deltaforceclient-win64-shipping.exe",
                     "leagueoflegends.exe", "csgo.exe", "cs2.exe",
                     "valorant.exe", "starfield.exe"}
            # 配置扩展（批次 10）: settings paths.extra_games / 环境变量,
            # 逗号分隔进程名 —— 新游戏零代码接入
            extra = get_configured_str("extra_games", "PURESIS_EXTRA_GAMES", "")
            for g in (extra or "").split(","):
                g = g.strip().lower()
                if g:
                    GAMES.add(g if g.endswith(".exe") else g + ".exe")
            for p in psutil.process_iter(['name']):
                try:
                    name = (p.info['name'] or "").lower()
                    if name in GAMES:
                        if "df" in name or "delta" in name:
                            self.current_game = "deltaforce_beacon"
                        else:
                            # 非三角洲游戏也回填名称(去扩展名) —— 2026-09-21
                            # 体检修复: 命中前 current_game 恒 unknown,
                            # game_name 判定与上下文注入全部落空
                            self.current_game = name.rsplit(".", 1)[0].upper()
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    # ---- 轻量抓屏 + OCR ----

    def _capture_and_ocr(self):
        """截屏 → 缩小到 1/4 → 灰度 → OCR → 关键字提取"""
        try:
            import pyautogui
            import pytesseract
            from PIL import Image

            screenshot = pyautogui.screenshot()

            # 缩小到 1/4 分辨率（宽高各一半）
            w, h = screenshot.size
            small = screenshot.resize((w // 2, h // 2), Image.BILINEAR)
            gray = small.convert('L')

            # OCR
            text = pytesseract.image_to_string(gray, lang='chi_sim')
            self.last_ocr_text = text

            # 关键字匹配
            self.matched_keywords = [kw for kw in self.SCENE_KEYWORDS if kw in text]

            # 战斗状态
            combat_kw = ["敌人", "开火", "击杀", "生命值", "health", "enemy", "目标"]
            self.battle_status = "active" if any(k in text for k in combat_kw) else "idle"

            # 终端反馈
            short = text.replace('\n', ' ')[:120].strip()
            if short:
                logger.debug(f"OCR: battle={self.battle_status} kw={self.matched_keywords}")

        except Exception as e:
            self._tick += 1
            if self._tick % 10 == 0:
                logger.warning(f"屏幕OCR失败: {e}")

    # ---- 对外接口 ----

    DEFAULT_GAME_NAME = "三角洲行动（烽火模式）"

    def get_game_summary(self) -> str:
        if not self.game_active:
            return ""

        game_name = self.DEFAULT_GAME_NAME if self.current_game == "deltaforce_beacon" else "游戏"

        parts = [f"当前正在玩{game_name}。"]

        if self.matched_keywords:
            uniq = list(dict.fromkeys(self.matched_keywords))  # 去重保序
            parts.append(f"画面中检测到关键词：{'、'.join(uniq[:8])}。")

        status_map = {"active": "正在交战中", "idle": "当前没有战斗"}
        parts.append(f"战斗状态：{status_map.get(self.battle_status, '未知')}。")

        return "".join(parts)

    def get_ocr_digest(self, max_chars: int = 120) -> str:
        """OCR 原文摘要（批次 10 边界突破）—— 打破「关键词匹配」范式上限。

        关键词表是封闭集（新游戏/新版本词永远滞后），而 OCR 原文本身携带
        词表覆盖外的信息（英雄名/技能名/聊天文字）。清洗规则：
        去空行 → 按行拼 → 截断 max_chars。乱码行交给 LLM 容错（词法噪声
        远小于「完全看不到画面文字」的信息损失）。
        """
        if not self.last_ocr_text:
            return ""
        cleaned = " ".join(
            line.strip() for line in self.last_ocr_text.splitlines() if line.strip()
        )
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:max_chars]

    def get_game_stats(self) -> dict:
        return {
            "current_game": self.current_game,
            "game_active": self.game_active,
            "battle_status": self.battle_status,
            "matched_keywords": self.matched_keywords,
            "last_ocr_text": self.last_ocr_text[:200] if self.last_ocr_text else "",
        }
