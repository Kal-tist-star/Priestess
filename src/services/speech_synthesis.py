"""语音服务 — 语音合成（TTS + RVC 后处理）mixin（从 voice_service 拆分）"""

import os
import sys
import time
import tempfile
import asyncio
import json
import threading
import subprocess

from ..utils.logger import get_logger

logger = get_logger(__name__)


class SpeechSynthesisMixin:
    """语音合成：TTS 朗读 + RVC 音色后处理"""
    def speak(self, text: str, persona_name: str = None):
        """朗读文本（非阻塞，专用线程合成 + 播放，不占用 asyncio 线程池）"""
        if not text:
            return
        with self._lock:
            if self.is_speaking:
                self._emit_error("正在朗读中，请稍候...")
                return
            self.is_speaking = True

        self.speaking_status.emit(True)
        self._stop_event.clear()
        threading.Thread(
            target=self._speak_sync, args=(text, persona_name),
            daemon=True,
        ).start()

    def set_routing_service(self, svc):
        """注册音频路由服务（游戏语音聊天用）"""
        self._routing_service = svc

    def set_cosyvoice_service(self, svc):
        """注册 CosyVoice 语音克隆服务（高音质 TTS，服务器未就绪时自动回退 edge-tts）"""
        self._cosyvoice_service = svc

    def set_gpt_sovits_service(self, svc):
        """注册 GPT-SoVITS few-shot 服务（银狼专用，音色+情感试听定稿；未就绪回退 CosyVoice）"""
        self._gpt_sovits_service = svc

    def stop_speaking(self):
        """停止朗读"""
        self._stop_event.set()
        with self._lock:
            self.is_speaking = False
        self._player.stop()
        self.speaking_status.emit(False)

    def _speak_sync(self, text: str, persona_name: str = None):
        """逐句 TTS：并行生成 → 顺序播放（大幅缩短句间停顿）

        引擎路由: 银狼 -> GPT-SoVITS few-shot(情感更丰富) -> CosyVoice -> edge-tts
                 其他角色 -> CosyVoice -> edge-tts
        """
        gs = getattr(self, '_gpt_sovits_service', None)
        if gs is not None and gs.supports(persona_name) and gs.is_ready():
            if self._speak_gpt(text, persona_name):
                return  # GPT-SoVITS 成功即止; 失败继续走 CosyVoice
        cv = getattr(self, '_cosyvoice_service', None)
        if cv is not None and cv.is_ready():
            self._speak_cosyvoice(text, persona_name)
            return

        from concurrent.futures import ThreadPoolExecutor, as_completed

        tmp_files = {}  # index → path
        try:
            if edge_tts is None:
                self._emit_error('缺少 edge-tts 模块')
                return

            voice_name, base_rate, base_pitch = self._get_voice_params(persona_name)
            sentences = self._split_sentences(text)
            if not sentences:
                return

            # 并行生成所有句子的 MP3
            def _gen_one(idx, sentence, emotion):
                if self._stop_event.is_set():
                    return None, None
                rate, pitch = self._emotion_params(emotion, base_rate, base_pitch)
                path = os.path.join(self._temp_dir, f"sp_{_uuid.uuid4().hex[:6]}_{idx}.mp3")
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    comm = edge_tts.Communicate(sentence, voice=voice_name, rate=rate, pitch=pitch)
                    loop.run_until_complete(comm.save(path))
                    return idx, path
                except Exception:
                    return idx, None
                finally:
                    loop.close()

            with ThreadPoolExecutor(max_workers=min(len(sentences), 6)) as pool:
                futures = {pool.submit(_gen_one, i, s, e): i for i, (s, e) in enumerate(sentences)}
                for future in as_completed(futures):
                    if self._stop_event.is_set():
                        break
                    idx, path = future.result()
                    if path:
                        tmp_files[idx] = path

            # 按顺序播放
            for i in range(len(sentences)):
                if self._stop_event.is_set():
                    break
                path = tmp_files.get(i)
                if path:
                    self._player.play_file(path, blocking=True)
                    try:
                        os.unlink(path)
                    except Exception:
                        pass

        except ImportError:
            self._emit_error('缺少 edge-tts 模块')
        except Exception as e:
            self._emit_error(f'语音失败: {e}')
        finally:
            for path in tmp_files.values():
                try:
                    if os.path.exists(path):
                        os.unlink(path)
                except Exception:
                    pass
            with self._lock:
                self.is_speaking = False
            self.speaking_status.emit(False)

    def _speak_gpt(self, text: str, persona_name: str = None) -> bool:
        """用 GPT-SoVITS few-shot 逐句合成并播放; 播放过至少一句返回 True"""
        gs = self._gpt_sovits_service
        played_any = False
        try:
            sentences = [s for s, _ in self._split_sentences(text)]
            for sentence in sentences:
                if self._stop_event.is_set():
                    break
                path = gs.synthesize(sentence, persona_name)
                if path:
                    played_any = True
                    self._player.play_file(path, blocking=True)
                    try:
                        os.unlink(path)
                    except Exception:
                        pass
        except Exception as e:
            self._emit_error(f'语音失败: {e}')
        finally:
            with self._lock:
                self.is_speaking = False
            self.speaking_status.emit(False)
        return played_any

    def _speak_cosyvoice(self, text: str, persona_name: str = None):
        """用 CosyVoice 零样本克隆逐句合成并播放"""
        cv = self._cosyvoice_service
        try:
            sentences = [s for s, _ in self._split_sentences(text)]
            for sentence in sentences:
                if self._stop_event.is_set():
                    break
                path = cv.synthesize(sentence, persona_name)
                if path:
                    self._player.play_file(path, blocking=True)
                    try:
                        os.unlink(path)
                    except Exception:
                        pass
        except Exception as e:
            self._emit_error(f'语音失败: {e}')
        finally:
            with self._lock:
                self.is_speaking = False
            self.speaking_status.emit(False)

    def _split_sentences(self, text: str) -> list:
        """把文本拆成句子，每句附带情绪标签

        返回 [(sentence, emotion), ...]
        emotion: neutral, question, exclaim, ellipsis, angry, sad, happy, whisper
        """
        import re
        # 按标点拆分
        # 先去掉情绪标签，避免 edge-tts 朗读 "(生气)" 之类的文字
        text = re.sub(
            r'[（(]\s*(?:生气|愤怒|喊叫|大怒|兴奋|激动|惊喜|开心|得意|笑声|大笑|炸毛|红温'
            r'|调侃|讽刺|鄙视|不耐烦|坚定|严肃|锐利|冷静|关切|担心|温柔|轻声|平静|慵懒'
            r'|悲伤|难过|失望|疲惫|害羞|怀念|偏执|不容拒绝|叹息|抽泣|停顿|嘟囔|急促'
            r'|惊讶|害怕|沮丧|紧张|焦虑|冷漠|嫌弃|无奈|宠溺|撒娇|期待|疑惑|恍然大悟|若有所思'
            r'|嘲讽|冷笑|骂骂咧咧)\s*[）)]', '', text
        )

        parts = re.split(r'(?<=[。！？.!?])\s*|(?<=\.{3})\s*', text)
        result = []
        for part in parts:
            part = part.strip()
            if not part:
                continue
            # 判断情绪
            if part.endswith('？') or part.endswith('?'):
                emotion = 'question'
            elif part.endswith('！') or part.endswith('!'):
                emotion = 'exclaim'
            elif part.endswith('…') or part.endswith('...'):
                emotion = 'ellipsis'
            elif '!' in part or '！' in part:
                emotion = 'exclaim'
            elif '?' in part or '？' in part:
                emotion = 'question'
            elif any(w in part for w in ['生气', '愤怒', '混蛋', '该死的', '滚']):
                emotion = 'angry'
            elif any(w in part for w in ['难过', '伤心', '哭', '泪']):
                emotion = 'sad'
            elif any(w in part for w in ['太好', '开心', '哈哈', '棒', '喜欢']):
                emotion = 'happy'
            elif any(w in part for w in ['悄悄', '小声', '秘密', '嘘']):
                emotion = 'whisper'
            else:
                emotion = 'neutral'
            result.append((part, emotion))
        return result

    def _emotion_params(self, emotion: str, base_rate: str, base_pitch: str) -> tuple:
        """根据情绪调整 rate 和 pitch

        基准参数来自角色人设，情绪在此基础上微调。
        """
        import re
        rate_val = int(re.sub(r'[^+\-\d]', '', base_rate) or '0')
        pitch_val = int(re.sub(r'[^+\-\d]', '', base_pitch) or '0')

        adjustments = {
            'neutral':  (0, 0),
            'question': (+8, +10),   # 问句：加快 + 升调
            'exclaim':  (-2, +5),    # 感叹：微慢 + 升调
            'ellipsis': (-12, -3),   # 省略：放慢 + 微降
            'angry':    (+3, +8),    # 生气：微快 + 升调
            'sad':      (-10, -5),   # 难过：放慢 + 降调
            'happy':    (+5, +6),    # 开心：加快 + 升调
            'whisper':  (-8, -3),    # 悄悄话：放慢 + 微降
        }
        dr, dp = adjustments.get(emotion, (0, 0))
        new_rate = f"{rate_val + dr:+d}%"
        new_pitch = f"{pitch_val + dp:+d}Hz"
        return new_rate, new_pitch

    def _rvc_postprocess_sync(self, mp3_path: str) -> str:
        """RVC 音色后处理（在线程中同步调用）。

        由于 VoiceService.preload_rvc() 已在启动时预加载 RVC 服务器，
        此处只做快速健康检查，服务器不可用时直接回退原始音频。
        """
        import subprocess
        import requests as _req

        ffmpeg_exe = self._find_exe('ffmpeg')
        if ffmpeg_exe is None:
            return mp3_path  # ffmpeg 不可用，跳过 RVC 后处理，返回原始 MP3

        popen_kwargs = dict(capture_output=True, timeout=15)
        if sys.platform == 'win32':
            popen_kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        result = subprocess.run(
            [ffmpeg_exe, '-y', '-i', mp3_path, '-ac', '1', '-ar', '44100',
             '-f', 'wav', '-loglevel', 'error', 'pipe:1'],
            **popen_kwargs,
        )
        if not result.stdout or len(result.stdout) < 100:
            return mp3_path

        # 快速健康检查（服务器应已由 preload_rvc 启动）
        try:
            r = _req.get('http://127.0.0.1:9870/health', timeout=2)
            if r.status_code != 200:
                return mp3_path  # 服务器未就绪，回退原始音频
        except Exception:
            return mp3_path  # 连接失败，回退原始音频

        # 调用 RVC 转换
        try:
            resp = _req.post(
                'http://127.0.0.1:9870/convert',
                data=result.stdout, timeout=60,
            )
            if resp.status_code == 200 and len(resp.content) > 100:
                out_path = mp3_path.rsplit('.', 1)[0] + '_rvc.wav'
                with open(out_path, 'wb') as fw:
                    fw.write(resp.content)
                return out_path
        except Exception:
            pass

        return mp3_path
