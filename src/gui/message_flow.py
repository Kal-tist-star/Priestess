"""主窗口 — 消息流 mixin（从 main_window 拆分）

用户输入→AI 回复→落屏/朗读/桌宠 的完整链路，加上四只轻量心跳
（主动消息 / 数据库体检 / 实时信息 / 微信同步）。

**为什么这四只心跳跟消息链路一片**：它们在 main_window 里本来就是连续一整块
（1804-2130 无间断），且都只摸 `chat_manager` / `chat_view` / `storage`
这三样东西 —— 整片剪切比拆成几块更容易逐字节核对。

`_update_pet_emotion` 没跟过来：它直接拨 `pet_overlay`，与
`_on_pet_clicked` / `_tick_pet` 同属桌宠一层，在 main_window 里保持连续。

方法体保持搬移前的逐字节形态；`asyncio` / `json` / `threading` 仍走方法内
延迟 import（与批 1 同一约定）。`CallState` / `Toast` 是这一片唯两的模块级依赖。
"""

from .chat_view import CallState
from .toast import Toast


class MessageFlowMixin:
    """从用户输入到回复落屏/朗读/桌宠的链路 + 四只轻量心跳"""


    def _handle_user_message(self, text):
        import asyncio
        asyncio.ensure_future(self._async_handle_message(text))

    def _handle_image_message(self, text: str, image_base64: str):
        """处理带图片的消息"""
        import asyncio
        asyncio.ensure_future(self._async_handle_image_message(text, image_base64))

    def _check_proactive(self):
        """定时检查是否需要主动发消息"""
        try:
            result = self.chat_manager.check_proactive()
            if result and result.get("content"):
                self.chat_view.display_ai_response(result["content"])
                from ..models.chat_message import ChatMessage
                msg = ChatMessage(
                    role="assistant",
                    content=result["content"],
                    metadata={"proactive": True, "type": result.get("type", "")}
                )
                if self.chat_manager.current_session:
                    self.chat_manager.current_session.add_message(msg)
                    self.chat_manager.storage.add_message(self.chat_manager.current_session.id, msg)
                # A 线 P3: 分享型主动消息投递成功后才标记"已分享"，否则素材留到下次
                try:
                    self.chat_manager._get_proactive(
                        self.chat_manager.current_session.persona_id
                    ).ack_proactive(result)
                except Exception:
                    pass
        except Exception as e:
            print(f"[MainWindow] 主动消息检查失败: {e}")

    def _db_health_check(self):
        """启动时数据库健康检查"""
        try:
            from ..utils.logger import get_logger
            logger = get_logger(__name__)
            storage = self.chat_manager.storage

            check = storage.check_integrity()
            if not check["ok"]:
                logger.warning(f"数据库异常: {check['issues']}")
                # 尝试修复
                storage.repair_if_corrupt()
            else:
                logger.info(f"数据库健康: {check['size_mb']}MB, {len(check.get('tables', []))}表")

            # 每周自动 VACUUM（检查上次 VACUUM 时间）
            import json
            from ..utils.path_utils import data_root
            state_path = data_root() / "cache" / "db_state.json"
            last_vacuum = None
            if state_path.exists():
                try:
                    with open(state_path, "r") as f:
                        last_vacuum = json.load(f).get("last_vacuum")
                except Exception:
                    pass

            from datetime import datetime
            needs_vacuum = True
            if last_vacuum:
                try:
                    lv = datetime.fromisoformat(last_vacuum)
                    if (datetime.now() - lv).days < 7:
                        needs_vacuum = False
                except Exception:
                    pass

            if needs_vacuum and check["ok"]:
                def _do_vacuum():
                    try:
                        storage.vacuum()
                        state_path.parent.mkdir(parents=True, exist_ok=True)
                        with open(state_path, "w") as f:
                            json.dump({"last_vacuum": datetime.now().isoformat()}, f)
                    except Exception:
                        pass
                import threading
                threading.Thread(target=_do_vacuum, daemon=True).start()

        except Exception:
            pass

    def _update_realtime_info(self):
        """更新实时信息（天气/热梗/节日）"""
        import asyncio
        try:
            from ..services.realtime_info import get_realtime_service
            rt = get_realtime_service()
            # 用 get_running_loop 而不是 get_event_loop：3.12 起后者在没有运行中的
            # 循环时会 DeprecationWarning，3.14 直接 RuntimeError。这里分两种情形：
            #   - 有运行中的循环（qasync 常态）：挂个 task，不阻塞 UI；
            #   - 没有（单元测试 / 退出期间）：asyncio.run 跑完即可。
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                asyncio.ensure_future(rt.update_all())
            else:
                asyncio.run(rt.update_all())
        except Exception as e:
            from ..utils.logger import get_logger
            logger = get_logger(__name__)
            logger.debug(f"实时信息更新失败: {e}")

    def _check_wechat_sync(self):
        """定时从 SQLite 检查微信端写入的新消息（双向同步）

        使用消息 (timestamp, role, content) 三元组去重，避免位置索引不同步导致重复。
        优先以数据库为准——数据库有但内存没有的消息才追加到UI。
        """
        try:
            if not self.chat_manager.current_session:
                return
            session_id = self.chat_manager.current_session.id
            db_session = self.chat_manager.storage.load_session(session_id)
            if not db_session or not db_session.messages:
                return

            mem_msgs = self.chat_manager.current_session.messages
            db_msgs = db_session.messages

            # 构建内存消息的去重集合 (timestamp, role, content)
            mem_keys = set()
            for m in mem_msgs:
                ts = m.timestamp.isoformat() if hasattr(m.timestamp, 'isoformat') else str(m.timestamp)
                mem_keys.add((ts, m.role, m.content))

            # 只追加数据库中存在但内存中没有的消息
            new_appended = False
            for db_msg in db_msgs:
                ts = db_msg.timestamp.isoformat() if hasattr(db_msg.timestamp, 'isoformat') else str(db_msg.timestamp)
                key = (ts, db_msg.role, db_msg.content)
                if key not in mem_keys:
                    self.chat_manager.current_session.messages.append(db_msg)
                    self.chat_view._add_message(db_msg.role, db_msg.content,
                                                db_session.persona_id,
                                                getattr(db_msg, 'timestamp', None))
                    mem_keys.add(key)
                    new_appended = True

            # 更新会话时间戳
            if new_appended:
                self.chat_manager.current_session.updated_at = db_session.updated_at

        except Exception:
            pass

    async def _async_handle_image_message(self, text: str, image_base64: str):
        """处理图片消息 — 先用视觉服务理解图片，再生成回复"""
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)

        # 先保存图片描述
        image_desc = ""
        try:
            from ..services.vision_service import describe_image_base64
            # 不传 deepseek_model —— 它是对话模型（v4-pro），不支持图像理解。
            # 视觉模型由 vision_service 自己从配置的 deepseek_vision_model 取。
            image_desc = describe_image_base64(image_base64)
        except Exception as e:
            logger.warning(f"图片识别失败: {e}")

        # 构建包含图片描述的消息
        full_text = text or "[图片]"
        if image_desc:
            full_text += f"\n\n[系统: 用户发送了一张图片，内容是: {image_desc}]"

        # 发送给 AI
        self.chat_manager.add_user_message(full_text)
        try:
            response = await self.chat_manager.get_ai_response()
            if response and response.content:
                self.chat_view.display_ai_response(response.content)
                self._maybe_speak(response.content)
                self._update_pet_emotion(response.metadata)
            else:
                self.chat_view.display_ai_response("[无回复 — 请检查API配置]")
        except Exception as e:
            logger.error(f"图片消息处理失败: {e}")
            self.chat_view.display_ai_response(f"[错误] {e}")

    async def _async_handle_message(self, text):
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        self.chat_manager.add_user_message(text)
        # P0 流式 TTS: 语音开启时走逐句流式(TTS 与 LLM 生成并行, 首音 -30~50%);
        # 任何异常回退旧非流式路径 —— 零功能损失
        import os
        if (os.environ.get('PURESIS_STREAM_TTS', '1') == '1'
                and self.config_manager.config.tts_enabled
                and self.config_manager.config.auto_speak):
            try:
                await self._async_handle_message_stream(text)
                return
            except Exception as e:
                logger.warning(f'流式 TTS 路径失败, 回退非流式: {e}')
        try:
            response = await self.chat_manager.get_ai_response()

            if response and response.content:
                self.chat_view.display_ai_response(response.content)
                self._maybe_speak(response.content)
                self._update_pet_emotion(response.metadata)
            else:
                self.chat_view.display_ai_response("[无回复 — 请检查API配置]")

            # 里程碑通知
            try:
                milestones = self.chat_manager.pop_pending_milestones()
                for ms in milestones:
                    self.chat_view._add_milestone_notification(ms)
            except Exception:
                pass

        except asyncio.TimeoutError:
            logger.warning("API 请求超时 (60s)")
            self.chat_view.display_ai_response("[请求超时 — 请检查网络和API配置]")
            Toast.error(self, "API 请求超时")
        except Exception as e:
            import traceback
            logger.error(f"API 调用失败: {traceback.format_exc()}")
            self.chat_view.display_ai_response(f"[API错误] {type(e).__name__}: {e}")
            Toast.error(self, f"API 错误: {type(e).__name__}")

    def _handle_stop(self):
        try:
            from ..core.local_llm_queue import LocalLLMQueue
            q = LocalLLMQueue.get_instance_sync()
            if q:
                q.stop()
        except Exception:
            pass

    def _handle_call_toggle(self):
        if self.chat_view.call_state == CallState.IDLE:
            self.chat_view.set_call_state(CallState.LISTENING)
            self.voice_service.start_recording(call_mode=True)
        else:
            self.chat_view.set_call_state(CallState.IDLE)
            self.voice_service.stop_recording()

    def _handle_voice_toggle(self, checked):
        if checked:
            self.voice_service.start_recording(call_mode=False)
        else:
            self.voice_service.stop_recording()

    def _apply_initial_pet_visibility(self):
        """启动时的桌宠态：读 `ui.pet_enabled`，浮层与输入行那只键同步。

        2026-10-29 实机反馈之前，`main_window.__init__` 里是硬编码的
        `self.pet_overlay.show()` + `pet_btn.setChecked(True)` —— 关掉浮层重启
        又回来。键必须**如实**反映浮层现状(P3C-4)：这里是浮层唯一被显示的地方
        （右键菜单只有"隐藏"），不这么设的话第一次点它是"勾上但什么都没发生"
        （setVisible(True) 打不开已经开着的浮层），用户得点两下才关得掉。

        搬来这里是 LOC 棘轮的缘故：`main_window.py` 有"只许下降"的行数上限，
        而这段本来就是 `_handle_pet_toggle` 的启动期兄弟。
        """
        if not hasattr(self, 'pet_overlay'):
            return
        on = True
        if getattr(self, 'config_manager', None) is not None:
            on = bool(self.config_manager.get("ui.pet_enabled", True))
        self.pet_overlay.setVisible(on)
        if hasattr(self, 'chat_view'):
            self.chat_view.pet_btn.setChecked(on)

    def _handle_pet_toggle(self, checked):
        """输入行的宠物键 → 桌宠浮层的开合(P3C-4; 此前只有 show, 没有回来的入口)

        hasattr 守卫是**必需**的: 键在 init_ui 里就建好了, 而 pet_overlay 在 __init__
        末尾才建 —— 两者之间若有任何路径拨到这只键, 裸引用就是 AttributeError。
        (与 _tick_pet / _on_pet_clicked 同一口径。)
        已知残余: 用户走桌宠右键菜单的"隐藏"时不会回写按钮状态(那条路径直连
        hide(), 不经过控制台) —— 要同步得给 DesktopOverlay 加可见性回调, 属周边
        改造(P4/P5), 本轮只登记。
        """
        if hasattr(self, 'pet_overlay'):
            self.pet_overlay.setVisible(bool(checked))
            # 落盘（2026-10-29）：这只键原来是纯运行时状态，关掉浮层重启又回来。
            # 右键菜单的「隐藏」这条路径不经过这里（直连 hide()），所以它仍不同步
            # 按钮、也不落盘 —— 已知残余，与上面那段说明同一口径。
            if getattr(self, 'config_manager', None) is not None:
                self.config_manager.set("ui.pet_enabled", bool(checked))

    def _on_voice_recognized(self, text):
        if text and text.strip():
            self._handle_user_message(text.strip())

    def _on_voice_error(self, msg):
        Toast.error(self, msg)

    def _on_speaking_status(self, active: bool):
        """朗读状态 → 通话区状态标签(朗读中可点击停止)"""
        try:
            if active:
                self.chat_view.set_call_state(CallState.SPEAKING)
            elif self.chat_view.call_state == CallState.SPEAKING:
                self.chat_view.set_call_state(CallState.IDLE)
        except Exception:
            pass

    async def _async_handle_message_stream(self, text):
        """P0 流式 TTS 消费: get_ai_response_stream 逐句 → display 攒全文(不变) +
        每句推入流式 TTS(与 LLM 生成并行) —— 首音延迟 = LLM 首句 + 合成, 而非全文+合成"""
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        started = self.voice_service.speak_stream_begin(persona)
        if not started:
            # 有朗读在进行 —— 回退非流式(调用方 catch)
            raise RuntimeError('tts busy')
        parts = []
        metadata = None
        try:
            async for sentence in self.chat_manager.get_ai_response_stream(
                    is_call_mode=False):
                parts.append(sentence)
                clean = sentence.strip()
                if clean and not clean.startswith('['):
                    self.voice_service.speak_stream_sentence(clean)
            full_text = ''.join(parts).strip()
            if full_text:
                self.chat_view.display_ai_response(full_text)
                # pet_emotion 门禁: 调用处必须是 X.metadata 形态(直取入库消息)
                session = self.chat_manager.current_session
                if session and session.messages:
                    self._update_pet_emotion(session.messages[-1].metadata)
            else:
                self.chat_view.display_ai_response('[无回复 — 请检查API配置]')
        finally:
            self.voice_service.speak_stream_end()

    def _maybe_speak(self, text):
        try:
            cfg = self.config_manager.config
            if not (cfg.tts_enabled and cfg.auto_speak):
                return
            if not text or text.startswith("["):
                return
            persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
            self.voice_service.speak(text, persona)
        except Exception:
            pass
