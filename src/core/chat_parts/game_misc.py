"""chat_manager 拆分批 3：C7/C8/C9（游戏回退 / 屏幕监听 / 杂项）

从 src/core/chat_manager.py 逐字节搬出，逻辑零改动。
见 docs/superpowers/plans/2026-10-03-chatmanager-split.md。
唯一例外同批 1：函数级相对导入的 `..` 加深一级为 `...`（本片在 chat_parts/ 下）。
"""

import os
from typing import List, Dict, Optional, Any

from ...utils.logger import get_logger

logger = get_logger(__name__)


class GameMiscMixin:
    """游戏感知、屏幕监听、队友语音、会话统计等外围方法"""

    def _build_game_context_fallback(self, game_name: str, keywords: list, speeches: list) -> str:

        """game_service 不可用时的简化回退"""

        parts = ["\n【游戏实时信息】"]

        parts.append(f"你正在陪伴玩家游玩{game_name}。")

        if keywords:

            parts.append(f"画面关键字：{'、'.join(keywords[:8])}。")

        if speeches:

            parts.append("近期队友发言：")

            for s in speeches[-5:]:

                parts.append(f"  - {s}")

        parts.append("请根据以上游戏信息自然地融入对话。保持回应简洁口语化。")

        return "\n".join(parts)



    # ---------------------------------------------------------

    # 游戏感知接口（由 chat_view 调用）

    # ---------------------------------------------------------



    def init_screen_service(self) -> bool:

        """懒初始化屏幕感知服务"""

        if self.screen_service is None:

            try:

                from ...services.screen_service import ScreenService

                self.screen_service = ScreenService()

                return True

            except Exception as e:

                logger.warning(f"ScreenService 初始化失败: {e}")

                return False

        return True



    def start_screen_monitoring(self):

        if self.init_screen_service():

            self.screen_service.start_monitoring()

        # 游戏知识库后台刷新（批次 10: LLM 训练知识可能过时, 联网补版本情报）
        if os.environ.get('PURESIS_GAME_KNOWLEDGE', '1') == '1':

            async def _refresh_knowledge():
                import asyncio as _aio
                from ...services.game_service import (
                    knowledge_is_stale, refresh_game_knowledge)
                name = self._get_config().config.game_name
                if knowledge_is_stale(name):
                    await _aio.to_thread(refresh_game_knowledge, name)

            self._spawn(_refresh_knowledge())

        # 队友语音识别（交付: 游戏模式边界突破）—— loopback 采集系统音频,
        # whisper 转写进 _teammate_speech_buffer（build_game_context 数据源）
        if os.environ.get("PURESIS_VOICE_LOOPBACK", "1") == "1":

            if self._voice_loopback is None:

                try:

                    from ...services.voice_loopback import VoiceLoopbackService

                    self._voice_loopback = VoiceLoopbackService(
                        on_text=self._on_teammate_speech)

                except Exception as e:

                    logger.warning(f"队友语音识别初始化失败: {e}")

                    self._voice_loopback = False  # False=已知不可用, 不再重试

            if self._voice_loopback:

                self._voice_loopback.start()

    def _on_teammate_speech(self, text: str):

        """loopback 回调: 队友语音文字入缓冲（线程安全—— GIL 原子 append）"""

        self._teammate_speech_buffer.append(text.strip())

        if len(self._teammate_speech_buffer) > 20:

            del self._teammate_speech_buffer[:-20]



    def stop_screen_monitoring(self):

        if self.screen_service:

            self.screen_service.stop_monitoring()

        if self._voice_loopback:

            self._voice_loopback.stop()



    def add_teammate_speech(self, text: str):

        """收到队友语音识别结果——加入缓冲区"""

        if text and text.strip():

            self._teammate_speech_buffer.append(text.strip())

            # 保留最近 20 条

            if len(self._teammate_speech_buffer) >= 20:

                self._teammate_speech_buffer = self._teammate_speech_buffer[-20:]



    def get_game_screen_summary(self) -> str:

        if self.screen_service:

            try:

                return self.screen_service.get_game_summary()

            except Exception:

                pass

        return ""



    # ---------------------------------------------------------

    # 游戏模式

    # ---------------------------------------------------------



    def toggle_game_mode(self) -> bool:

        self.is_game_mode = not self.is_game_mode

        return self.is_game_mode



    def set_game_mode(self, enabled: bool):

        self.is_game_mode = enabled

        # TTS device 场景联动（2026-09-22 用户拍板）: 游戏开 → CPU 让显存;
        # 游戏关 → GPU 提速合成。后台线程, 不阻塞 toggle。
        import threading as _th
        _th.Thread(target=self._switch_tts_for_game_mode, args=(enabled,),
                   daemon=True).start()

    def _switch_tts_for_game_mode(self, game_on: bool):
        """游戏模式切换 → GPT-SoVITS device 重启(游戏 CPU / 聊天 GPU)"""
        try:
            import os as _os
            if _os.environ.get('PURESIS_TTS_AUTO_SWITCH', '1') != '1':
                return
            cfg = self._get_config().config
            if not getattr(cfg, 'tts_enabled', False):
                return  # 语音输出没开, 不折腾服务
            from ...services.gpt_sovits_service import switch_tts_device
            switch_tts_device(use_gpu=not game_on)
        except Exception as e:
            logger.warning(f'TTS device 场景切换失败: {e}')



    # ---------------------------------------------------------

    # 辅助方法

    # ---------------------------------------------------------



    def _ensure_session(self):

        if not self.current_session:

            self.ensure_initial_session()



    def get_session_stats(self, session_id: str) -> Dict[str, Any]:

        return self.storage.get_session_stats(session_id)

    def export_session(self, session_id: str, fmt: str = "json") -> Optional[str]:

        return self.storage.export_session(session_id, fmt)



    def get_all_persona_sessions(self) -> List[Dict[str, Any]]:

        return self.storage.list_sessions(limit=100)
