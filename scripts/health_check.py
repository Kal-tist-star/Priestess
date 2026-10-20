# -*- coding: utf-8 -*-
"""普瑞赛斯 · 一键健康自检（交付验收 A2 配套, 2026-09-21）

用法: python scripts/health_check.py
检查: API 配置 / 语音服务连通 / 模型权重 / 参考音频 / ffmpeg / 数据目录
输出: ✅ 通过 · ⚠️ 降级 · ❌ 缺失, 退出码 0(全过或仅降级) / 1(有缺失)
"""
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

results = []


def check(name, ok, detail="", warn=False):
    mark = "✅" if ok else ("⚠️" if warn else "❌")
    results.append((name, ok, warn))
    print(f"{mark} {name}: {detail}")


def main():
    from src.utils.path_utils import get_configured_str, project_root
    root = project_root()
    print(f"项目根: {root}\n")

    # ── 1. API 配置 ──
    try:
        import json
        cfg = json.loads((root / "config" / "settings.json").read_text(encoding="utf-8"))
        key = (cfg.get("api") or {}).get("deepseek_api_key") or ""
        check("DeepSeek API key", len(key) > 20, "已配置(DPAPI 加密)" if key else "未配置")
    except Exception as e:
        check("DeepSeek API key", False, f"读取失败: {e}")

    # ── 2. 语音服务 ──
    try:
        import requests
        sess = requests.Session()
        sess.trust_env = False  # localhost 禁走系统代理(2026-09-21 体检教训)
        gs_base = get_configured_str("gpt_sovits_api_base", "GPT_SOVITS_API_BASE",
                                     "http://127.0.0.1:9881")
        cv_base = get_configured_str("cosyvoice_api_base", "COSYVOICE_API_BASE",
                                     "http://127.0.0.1:9885")
        try:
            r = sess.get(f"{gs_base}/tts", timeout=(2, 5))
            check("GPT-SoVITS 服务", r.status_code == 200,
                  f"{gs_base} → HTTP {r.status_code}" + ("" if r.status_code == 200 else "(未启动或异常)"),
                  warn=True)
        except Exception as e:
            check("GPT-SoVITS 服务", False, f"{gs_base} 不可达({type(e).__name__}) —— 语音克隆不可用, 对话不受影响", warn=True)
        try:
            r = sess.get(f"{cv_base}/health", timeout=(2, 5))
            check("CosyVoice 服务", r.status_code == 200,
                  f"{cv_base} → HTTP {r.status_code}" + ("" if r.status_code == 200 else "(未启动)"),
                  warn=True)
        except Exception as e:
            check("CosyVoice 服务", False, f"{cv_base} 不可达 —— 其他角色语音回退系统 TTS", warn=True)
    except ImportError as e:
        check("requests", False, f"缺失: {e}")

    # ── 3. 参考音频 ──
    ref = root / "data" / "reference_audio" / "silver_wolf"
    need = ["voice.wav", "ref_2.wav", "ref_3.wav", "ref_4.wav", "transcript.txt"]
    missing = [f for f in need if not (ref / f).exists()]
    check("银狼参考音频", not missing,
          f"{len(need) - len(missing)}/{len(need)} 在位" + (f", 缺 {missing}" if missing else ""))

    # ── 4. 微调权重 ──
    ft_default = str(Path(root.anchor) / "sw_ft")
    ft_dir = Path(get_configured_str("gpt_sovits_ft_dir", "GPT_SOVITS_FT_DIR", ft_default))
    gpt_w = ft_dir / "silver_wolf-e4.ckpt"
    sov_w = ft_dir / "silver_wolf_e8_s1480.pth"
    both = gpt_w.exists() and sov_w.exists()
    check("银狼微调权重", both, f"{ft_dir} " + ("在位" if both else "缺失(将回退零样本音色)"), warn=True)

    # ── 5. BGE-M3 模型（语义记忆）──
    try:
        from src.services.semantic_memory import _model_dir
        mdir = Path(_model_dir())
        has_model = mdir.exists() and any(mdir.glob("*.safetensors"))
        check("BGE-M3 语义模型", has_model, str(mdir) + (" 在位" if has_model else " 缺失(语义检索将降级纯词法)"), warn=True)
    except Exception as e:
        check("BGE-M3 语义模型", False, f"检查失败: {e}", warn=True)

    # ── 6. ffmpeg ──
    ff = shutil.which("ffmpeg")
    if not ff:
        for p in ("C:/ffmpeg/bin/ffmpeg.exe", "F:/ffmpeg-8.1-full_build/bin/ffmpeg.exe",
                  "D:/ffmpeg/bin/ffmpeg.exe"):
            if os.path.exists(p):
                ff = p
                break
    configured = get_configured_str("ffmpeg_path", "FFMPEG_PATH")
    if configured and os.path.exists(configured):
        ff = configured
    check("ffmpeg", bool(ff), ff or "未找到(语音播放/音频处理不可用)", warn=True)

    # ── 7. 数据目录 ──
    try:
        mdir = root / "data" / "memories"
        mdir.mkdir(parents=True, exist_ok=True)
        probe = mdir / ".health_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        db = root / "data" / "chats.db"
        size = f"{db.stat().st_size / 1024:.0f}KB" if db.exists() else "尚无(首启创建)"
        check("数据目录可写", True, f"data/memories ✓ · chats.db: {size}")
    except Exception as e:
        check("数据目录可写", False, f"写入失败: {e}")

    # ── 汇总 ──
    fails = [n for n, ok, w in results if not ok and not w]
    warns = [n for n, ok, w in results if not ok and w]
    print(f"\n总计: {len(results)} 项 · ✅ {len(results) - len(fails) - len(warns)} · "
          f"⚠️ {len(warns)} {warns if warns else ''} · ❌ {len(fails)} {fails if fails else ''}")
    if fails:
        print("❌ 有缺失项 —— 对话可用但相关功能不可用, 按上方提示补齐。")
        return 1
    print("✅ 核心链路全通过(⚠️ 项为可选增强)。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
