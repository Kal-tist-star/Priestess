"""桌面消息输入、正式回复展示与语音订阅，以及轻量后台检查。"""

from .chat_view import CallState
from .toast import Toast
from .input_submission import InputSubmissionMixin
from ..services.storage_input import UserMessageSaveError
from ..models.chat_message import is_silent_reply
from contextlib import suppress
from dataclasses import dataclass
from ..core.reply_scope import capture_reply_scope


_IMAGE_TIMEOUT = 30


class TTSUnavailable(RuntimeError):
    """语音尚未开始，可以安全改用普通生成。"""


@dataclass
class ReplyRequest:
    session_id: str | None
    task: object = None
    state: str = "running"
    saving: bool = False


def _is_current_reply(chat_manager, session):
    current = chat_manager.current_session
    return (session is not None and current is not None
            and current.id == session.id)


class MessageFlowMixin(InputSubmissionMixin):
    """从用户输入到回复落屏/朗读/桌宠的链路 + 四只轻量心跳"""


    def _handle_user_message(self, text):
        from time import perf_counter
        from uuid import uuid4
        self._turn_t = {"turn_id": uuid4().hex[:12], "t_submit": perf_counter()}
        submission = self._composer_submission()
        self._start_reply(lambda scope: self._async_handle_message(text, scope, submission), submission)

    def _handle_image_message(self, text: str, image_base64: str):
        """处理带图片的消息"""
        from time import perf_counter
        from uuid import uuid4
        self._turn_t = {"turn_id": uuid4().hex[:12], "t_submit": perf_counter()}
        submission = self._composer_submission()
        self._start_reply(lambda scope: self._async_handle_image_message(text, image_base64, scope, submission), submission)

    def _start_reply(self, factory, submission=None):
        """桌面聊天一次只运行一个请求；强引用任务，停止后才允许继续发送。"""
        import asyncio
        previous = getattr(self, "_reply_request", None)
        if previous and previous.task and not previous.task.done():
            Toast.info(self, "正在回复，请等待或先停止生成")
            return
        try:
            self.chat_manager._ensure_session()
            scope = capture_reply_scope(self.chat_manager)
        except Exception:
            if submission:
                self.chat_view.submission_failed(submission, '会话未能建立')
            else:
                Toast.error(self, '会话未能建立，尚未开始生成')
            self.chat_view.set_reply_state('failed')
            return
        request = ReplyRequest(scope.session.id if scope.session else None, saving=True)
        self._reply_request = request
        self.chat_view.set_reply_state("saving")

        async def run():
            try:
                await factory(scope)
                if request.state == "cancelling":
                    request.state = "cancelled"
                if request.state == "running":
                    request.state = "completed"
            except asyncio.CancelledError:
                request.state = "cancelled"
                raise
            except UserMessageSaveError:
                request.state = "failed"
            except Exception:
                request.state = "failed"
                from ..utils.logger import get_logger
                get_logger(__name__).exception("桌面回复任务失败")
                if _is_current_reply(self.chat_manager, scope.session):
                    Toast.error(self, "回复失败，请重试")

        def finished(task):
            request.saving = False
            # cancel() 发生在协程首次执行前时，run 的 finally 不会运行。
            if task.cancelled():
                request.state = "cancelled"
                if submission and self._composer_submission() is submission:
                    self.chat_view.submission_failed(submission, "发送已取消")
            if getattr(self, "_reply_request", None) is request:
                self.chat_view.set_reply_state(request.state)

        request.task = asyncio.ensure_future(run())
        request.task.add_done_callback(finished)

    def _set_reply_outcome(self, state):
        import asyncio
        request = getattr(self, "_reply_request", None)
        if request and request.task is asyncio.current_task():
            request.state = state

    async def _display_reply(self, response, session, *, speak=True):
        """所有输出入口展示同一正式消息与里程碑。"""
        if is_silent_reply(response):
            if getattr(self, "_turn_t", None):
                self._turn_t["silence"] = True
            self._write_turn_row(response)
            return
        if not response or not response.content:
            self._set_reply_outcome("failed")
        elif (response.metadata or {}).get("is_error"):
            self._set_reply_outcome("failed")
        if not _is_current_reply(self.chat_manager, session):
            return
        if response and response.content:
            import asyncio
            from ..core.reply_generation import segment_plan
            pacing = (response.metadata or {}).get("pacing")
            plan = segment_plan(response.content, **pacing) if pacing else [(response.content, 0)]
            for index, (piece, delay) in enumerate(plan):
                if delay:
                    await asyncio.sleep(delay / 1000)
                if not _is_current_reply(self.chat_manager, session):
                    return
                if len(plan) > 1:
                    self.chat_view.display_ai_response(piece, source=response)
                else:
                    self.chat_view.display_ai_response(piece)
                if index == 0:
                    if getattr(self, "_turn_t", None):
                        self._turn_t.update(segments=len(plan), delay_total_ms=sum(d for _, d in plan))
                    self._write_turn_row(response)
            if (response.metadata or {}).get("session_save_failed"):
                Toast.warning(self, "回复已保存，但会话信息保存失败")
            if (response.metadata or {}).get("outbound_failed"):
                Toast.warning(self, "回复已保存，但发送失败，请检查连接")
            if (response.metadata or {}).get("post_reply_failed"):
                Toast.warning(self, "回复已保存，部分后续更新未完成")
            if speak and not (response.metadata or {}).get("is_error"):
                self._maybe_speak(response.content)
            self._update_pet_emotion(response.metadata)
        else:
            self.chat_view.display_ai_response("[无回复 — 请检查API配置]")
            self._write_turn_row(response)
        try:
            for milestone in self.chat_manager.pop_pending_milestones():
                self.chat_view._add_milestone_notification(milestone)
        except Exception:
            pass

    def _write_turn_row(self, response):
        t = getattr(self, "_turn_t", None)
        if not t:
            return
        self._turn_t = None
        from time import perf_counter
        from ..utils import perf_log
        now = perf_counter()
        meta = (response.metadata or {}) if response is not None else {}
        session = self.chat_manager.current_session
        t.setdefault("t_first_bubble", now)
        t.setdefault("t_first_token", t["t_first_bubble"])
        t.update({
            "kind": "turn",
            "persona": getattr(session, "persona_id", "") or "",
            "session_id": getattr(session, "id", "") or "",
            "t_first_bubble": t["t_first_bubble"],
            "t_done": now,
            "length": len(response.content or "") if response is not None else 0,
            "silence": bool(meta.get("silence")) or bool(t.get("silence")),
            "error": bool(meta.get("is_error")),
            "retry_count": (meta.get("postprocess_trace") or {}).get("retry_count", 0),
        })
        perf_log.write_row("turn.jsonl", t)

    def _check_proactive(self):
        """定时检查是否需要主动发消息"""
        request = getattr(self, "_reply_request", None)
        if request and request.task and not request.task.done():
            return
        try:
            result = self.chat_manager.check_proactive()
            if result and result.get("content"):
                session = self.chat_manager.current_session
                proactive = self.chat_manager._get_proactive(session.persona_id)
                if not proactive.reserve(result):
                    return
                from ..models.chat_message import ChatMessage
                msg = ChatMessage(role="assistant", content=result["content"],
                                  metadata={"proactive": True, "type": result["type"],
                                            "delivery_id": result["delivery_id"]})
                try:
                    if not proactive.can_deliver(result):
                        return
                    if not self.chat_manager.storage.add_message(session.id, msg):
                        return
                    session.add_message(msg)
                    self.chat_view.display_ai_response(msg.content)
                    proactive.ack_proactive(result)
                finally:
                    proactive.release(result)
        except Exception as e:
            print(f"[MainWindow] 主动消息检查失败: {e}")

    def _db_health_check(self):
        """在后台检查数据库，窗口可继续接收输入。"""
        import threading
        threading.Thread(target=self._inspect_database, args=(self.chat_manager.storage,),
                         name="database-health", daemon=True).start()

    @staticmethod
    def _inspect_database(storage):
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        try:
            check = storage.check_integrity()
            if not check["ok"]:
                logger.warning(f"数据库异常: {check['issues']}")
                return
            logger.info(f"数据库健康: {check['size_mb']}MB, {len(check.get('tables', []))}表")
            from datetime import datetime, timedelta
            from ..utils.atomic_json import load_json_or, save_json_atomic
            from ..utils.path_utils import data_root
            from ..utils.state_lock import state_lock
            state_path = data_root() / "cache" / "db_state.json"
            with state_lock(state_path):
                raw = load_json_or(state_path, {}).get("last_vacuum")
                try:
                    if raw and datetime.now() - datetime.fromisoformat(raw) < timedelta(days=7):
                        return
                except (TypeError, ValueError):
                    pass
                if storage.vacuum():
                    save_json_atomic(state_path, {"last_vacuum": datetime.now().isoformat()})
        except Exception as exc:
            logger.warning(f"数据库维护未完成: {exc}")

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

    def _check_external_messages(self):
        """定时从 SQLite 检查其他渠道写入的新消息（双向同步）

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
                    mem_keys.add(key)
                    if is_silent_reply(db_msg):
                        continue
                    self.chat_view._add_message(db_msg.role, db_msg.content,
                                                db_session.persona_id,
                                                getattr(db_msg, 'timestamp', None))
                    new_appended = True

            # 更新会话时间戳
            if new_appended:
                self.chat_manager.current_session.updated_at = db_session.updated_at

        except Exception:
            pass

    async def _async_handle_image_message(self, text: str, image_base64: str, reply_scope=None, submission=None):
        """原输入与附件提交后，再在后台识别图片。"""
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        session, message = await self._persist_input(text or "[图片]", reply_scope, submission, image_base64)
        try:
            from ..services.vision_service import describe_image_base64
            from ..services.sticker_service import sticker_meaning
            image_desc = await asyncio.wait_for(
                asyncio.to_thread(describe_image_base64, image_base64), _IMAGE_TIMEOUT)
            if image_desc and image_desc.strip():
                persona = self.chat_manager.persona_manager.get_persona(session.persona_id)
                meaning = sticker_meaning(image_desc, getattr(persona, "name", ""))
                message.metadata['image_description'] = image_desc
                if meaning:
                    message.metadata['sticker_meaning'] = meaning
                else:
                    message.metadata.pop('sticker_meaning', None)
                ok = await asyncio.to_thread(self.chat_manager.storage.save_input_image_description,
                                             session.id, message.metadata['submission_id'], image_desc, meaning)
                if not ok and _is_current_reply(self.chat_manager, session):
                    Toast.warning(self, "图片说明未保存，原消息和附件已保留")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("图片识别失败: %s", type(e).__name__)
            if _is_current_reply(self.chat_manager, session):
                Toast.warning(self, "图片识别失败，原消息和附件已保留")
        if not reply_scope and not _is_current_reply(self.chat_manager, session):
            return
        try:
            response = await self.chat_manager.get_ai_response(
                **({"_reply_scope": reply_scope} if reply_scope else {}))
            await self._display_reply(response, session)
        except Exception as e:
            self._set_reply_outcome("failed")
            logger.error(f"图片消息处理失败: {e}")
            if not _is_current_reply(self.chat_manager, session):
                return
            self.chat_view.display_ai_response(f"[错误] {e}")

    async def _async_handle_message(self, text, reply_scope=None, submission=None):
        import asyncio
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        session, _ = await self._persist_input(text, reply_scope, submission)
        # 只有语音尚未开始时才回退普通生成；模型中断不自动重发。
        import os
        if (os.environ.get('PURESIS_STREAM_TTS', '1') == '1'
                and self.config_manager.config.tts_enabled
                and self.config_manager.config.auto_speak):
            try:
                await self._async_handle_message_stream(text, reply_scope)
                return
            except TTSUnavailable as e:
                logger.warning(f'语音未开始，改用普通生成: {e}')
                if not reply_scope and not _is_current_reply(self.chat_manager, session):
                    return
            except Exception as e:
                self._set_reply_outcome("failed")
                logger.exception("流式回复失败")
                if _is_current_reply(self.chat_manager, session):
                    self.chat_view.display_ai_response(f"[API错误] {type(e).__name__}: {e}")
                return
        try:
            response = await self.chat_manager.get_ai_response(
                **({"_reply_scope": reply_scope} if reply_scope else {}))
            await self._display_reply(response, session)
        except asyncio.TimeoutError:
            self._set_reply_outcome("failed")
            logger.warning("API 请求超时 (60s)")
            if not _is_current_reply(self.chat_manager, session):
                return
            self.chat_view.display_ai_response("[请求超时 — 请检查网络和API配置]")
            Toast.error(self, "API 请求超时")
        except Exception as e:
            self._set_reply_outcome("failed")
            import traceback
            logger.error(f"API 调用失败: {traceback.format_exc()}")
            if not _is_current_reply(self.chat_manager, session):
                return
            self.chat_view.display_ai_response(f"[API错误] {type(e).__name__}: {e}")
            Toast.error(self, f"API 错误: {type(e).__name__}")

    def _handle_stop(self):
        request = getattr(self, "_reply_request", None)
        if request and request.task and not request.task.done():
            request.state = "cancelling"
            request.task.cancel()
            self.chat_view.set_reply_state("cancelling")
        if hasattr(self, "voice_service"):
            self.voice_service.stop_speaking()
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

    async def _async_handle_message_stream(self, text, reply_scope=None):
        """语音订阅句子事件；界面只显示共享流程的正式结果。"""
        from contextlib import aclosing
        from ..utils.logger import get_logger
        logger = get_logger(__name__)
        session = reply_scope.session if reply_scope else self.chat_manager.current_session
        persona = session.persona_id if session else ""
        try:
            started = self.voice_service.speak_stream_begin(persona)
        except Exception as error:
            raise TTSUnavailable(str(error)) from error
        if not started:
            raise TTSUnavailable('tts busy')
        voice_available = True
        try:
            async with aclosing(self.chat_manager.get_ai_response_events(
                    is_call_mode=False,
                    **({"_reply_scope": reply_scope} if reply_scope else {}))) as events:
                async for event in events:
                    if event.kind == "sentence":
                        if getattr(self, "_turn_t", None) and "t_first_token" not in self._turn_t:
                            from time import perf_counter as _pc
                            self._turn_t["t_first_token"] = _pc()
                        clean = event.text.strip()
                        if (voice_available and _is_current_reply(self.chat_manager, session)
                                and clean and not clean.startswith('[')):
                            try:
                                self.voice_service.speak_stream_sentence(clean)
                            except Exception:
                                voice_available = False
                                logger.exception("逐句朗读失败，继续完成对话")
                                with suppress(Exception):
                                    self.voice_service.stop_speaking()
                    elif event.kind == "completed":
                        await self._display_reply(event.message, session, speak=False)
                    elif event.kind == "partial":
                        self._set_reply_outcome("partial")
                        if _is_current_reply(self.chat_manager, session):
                            if event.message:
                                self.chat_view.display_ai_response(event.message.content)
                            Toast.warning(self, "回复中断，以上内容尚未完成，请重试")
        finally:
            try:
                self.voice_service.speak_stream_end()
            except Exception:
                logger.exception("结束逐句朗读失败")

    def _preview_voice(self):
        session = self.chat_manager.current_session
        persona = session.persona_id if session else None
        runtime = getattr(self, "_gpt_runtime", None)
        if runtime is not None and self.gpt_sovits_service.supports(persona):
            runtime.ensure_started(persona)
            if runtime.starting:
                self.settings_panel.show_voice_preview_result("GPT-SoVITS 正在加载，请稍后再试听")
                return
        if not self.voice_service.speak("你好，这是当前角色的语音试听。", persona, preview=True):
            self.settings_panel.show_voice_preview_result("正在朗读，请结束后再试听")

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
