"""CosyVoice2 vs GPT-SoVITS 零样本 A/B 对比

同一句文本分别请求两个引擎,输出到 cache/tts_ab/<engine>/line<N>.wav
用法(用任一有 requests 的 python 运行):
    python scripts/tts_ab_test.py
"""
import json
import os
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF_DIR = os.path.join(ROOT, 'data', 'reference_audio', 'silver_wolf')
OUT = os.path.join(ROOT, 'cache', 'tts_ab_fs')

LINES = [
    "嗨！我是银狼，你的黑客朋友。",
    "怎么样？游戏打不过去就来找我，我黑进服务器把难度调低就行。别当真，这种事我干过不少次了。",
    "站在你面前的只是一个全息投影，真正的我正躺在冰水浴缸里泡着。宇宙的游戏规则，本来就是用来打破的。",
]


def prompt_text():
    with open(os.path.join(REF_DIR, 'transcript.txt'), 'rb') as f:
        return f.read().decode('utf-8-sig').strip()


def cosyvoice(text, i):
    url = 'http://127.0.0.1:9885/synthesize'
    payload = {
        'text': text,
        'prompt_text': prompt_text(),
        'prompt_wav': os.path.join(REF_DIR, 'voice.wav'),
    }
    t0 = time.time()
    r = requests.post(url, json=payload, timeout=600)
    r.raise_for_status()
    path = os.path.join(OUT, 'cosyvoice', f'line{i}.wav')
    with open(path, 'wb') as f:
        f.write(r.content)
    return path, time.time() - t0


def gpt_sovits(text, i):
    url = 'http://127.0.0.1:9881/tts'
    payload = {
        'text': text,
        'text_lang': 'zh',
        'ref_audio_path': os.path.join(REF_DIR, 'voice.wav'),
        'aux_ref_audio_paths': [
            os.path.join(REF_DIR, f'ref_{n}.wav') for n in (2, 3, 4)
        ],
        'prompt_text': prompt_text(),
        'prompt_lang': 'zh',
        'text_split_method': 'cut5',
        'media_type': 'wav',
        'parallel_infer': True,
        'batch_size': 1,
        'speed_factor': 1.0,
        'seed': -1,
        'top_k': 5,
        'top_p': 1.0,
        'temperature': 1.0,
        'repetition_penalty': 1.35,
    }
    t0 = time.time()
    r = requests.post(url, json=payload, timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f'gpt_sovits {r.status_code}: {r.text[:300]}')
    path = os.path.join(OUT, 'gpt_sovits', f'line{i}.wav')
    with open(path, 'wb') as f:
        f.write(r.content)
    return path, time.time() - t0


def wait_ready(url, name):
    for _ in range(180):
        try:
            requests.get(url, timeout=3)
            print(f'{name} ready', flush=True)
            return
        except Exception:
            time.sleep(2)
    raise SystemExit(f'{name} 未就绪')


def main():
    os.makedirs(os.path.join(OUT, 'cosyvoice'), exist_ok=True)
    os.makedirs(os.path.join(OUT, 'gpt_sovits'), exist_ok=True)
    wait_ready('http://127.0.0.1:9885/health', 'cosyvoice')
    for i, text in enumerate(LINES, 1):
        p, dt = cosyvoice(text, i)
        print(f'line{i} cosyvoice {dt:.1f}s -> {p}', flush=True)
    wait_ready('http://127.0.0.1:9881/health', 'gpt_sovits')
    for i, text in enumerate(LINES, 1):
        p, dt = gpt_sovits(text, i)
        print(f'line{i} gpt_sovits {dt:.1f}s -> {p}', flush=True)
    print('DONE: 试听目录 ' + os.path.normpath(OUT))


if __name__ == '__main__':
    main()
