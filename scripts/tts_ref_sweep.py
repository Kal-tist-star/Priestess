"""GPT-SoVITS few-shot 参考音频组合扫描 — 找音色最贴银狼的配置

用法: python scripts/tts_ref_sweep.py   (GPT-SoVITS api 需在 9881 运行)
输出: cache/tts_round2/<variant>/line<N>.wav
"""
import os
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, 'data', 'reference_audio', 'silver_wolf')
OUT = os.path.join(ROOT, 'cache', 'tts_round2')
# 微调权重目录：settings.json paths.gpt_sovits_ft_dir > 环境变量 > 盘符根 sw_ft。
# （服务端对 URL 里的中文路径解码会乱码，所以这个目录必须是 ASCII 路径。）
sys.path.insert(0, ROOT)
from src.utils.path_utils import get_configured_str as _get_cfg  # noqa: E402
FT_DIR = _get_cfg('gpt_sovits_ft_dir', 'GPT_SOVITS_FT_DIR',
                  os.path.splitdrive(ROOT)[0] + '/sw_ft').rstrip('/')

LINES = [
    "嗨！我是银狼，你的黑客朋友。",
    "怎么样？游戏打不过去就来找我，我黑进服务器把难度调低就行。别当真，这种事我干过不少次了。",
    "站在你面前的只是一个全息投影，真正的我正躺在冰水浴缸里泡着。宇宙的游戏规则，本来就是用来打破的。",
]


def ref_text(name):
    stem = 'transcript' if name == 'voice' else name
    p = os.path.join(REF, stem + '.txt')
    with open(p, 'rb') as f:
        return f.read().decode('utf-8-sig').strip()


def synth(primary, aux, prompt_txt, out_dir, tag, **sampling):
    os.makedirs(out_dir, exist_ok=True)
    payload = {
        'text': LINES[0] if tag is None else None,
        'text_lang': 'zh',
        'ref_audio_path': os.path.join(REF, primary),
        'aux_ref_audio_paths': [os.path.join(REF, a) for a in aux],
        'prompt_text': prompt_txt,
        'prompt_lang': 'zh',
        'text_split_method': 'cut5',
        'media_type': 'wav',
        'parallel_infer': True,
        'batch_size': 1,
        'speed_factor': 1.0,
        'seed': -1,
        'top_k': sampling.get('top_k', 5),
        'top_p': sampling.get('top_p', 1.0),
        'temperature': sampling.get('temperature', 1.0),
        'repetition_penalty': sampling.get('repetition_penalty', 1.35),
    }
    for i, text in enumerate(LINES, 1):
        payload['text'] = text
        r = requests.post('http://127.0.0.1:9881/tts', json=payload, timeout=300)
        if r.status_code != 200:
            print(f'[{tag}] line{i} FAIL {r.status_code}: {r.text[:200]}', flush=True)
            continue
        with open(os.path.join(out_dir, f'line{i}.wav'), 'wb') as f:
            f.write(r.content)
        print(f'[{tag}] line{i} ok ({len(r.content)}B)', flush=True)


def swap_weights():
    for ep, path in [
        ('set_gpt_weights', f'{FT_DIR}/silver_wolf-e4.ckpt'),
        ('set_sovits_weights', f'{FT_DIR}/silver_wolf_e8_s1480.pth'),
    ]:
        r = requests.get(f'http://127.0.0.1:9881/{ep}', params={'weights_path': path}, timeout=120)
        print(f'{ep}: {r.text[:80]}', flush=True)


def main():
    for _ in range(120):
        try:
            requests.get('http://127.0.0.1:9881/tts', timeout=2)
            break
        except Exception:
            time.sleep(3)
    swap_weights()
    base = dict()
    variants = [
        # (名称, 主参考, 辅参考列表, 采样参数)
        ('v1_multi_aux', 'voice.wav', ['ref_2.wav', 'ref_3.wav', 'ref_4.wav'], base),
        ('v2_voice_only', 'voice.wav', [], base),
        ('v3_ref4_only', 'ref_4.wav', [], base),
        ('v4_voice_ref4', 'voice.wav', ['ref_4.wav'], {'temperature': 0.85, 'top_k': 3}),
    ]
    for name, primary, aux, sampling in variants:
        txt = ref_text(os.path.splitext(primary)[0])
        synth(primary, aux, txt, os.path.join(OUT, name), name, **sampling)
    print('DONE -> ' + os.path.normpath(OUT))


if __name__ == '__main__':
    main()
