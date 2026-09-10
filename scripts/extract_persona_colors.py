"""从内置角色立绘/贴纸提取招牌配色 (用于 UI 角色专属色定盘)

用法: python scripts/extract_persona_colors.py
"""
import colorsys
import glob
import os
from collections import Counter

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
A = os.path.join(ROOT, 'assets')

PERSONAS = {
    '银狼': [os.path.join(A, 'avatars', 'silver_wolf.png')]
            + glob.glob(os.path.join(A, 'chibi', '*Silver Wolf*.png'))
            + glob.glob(os.path.join(A, 'stickers', 'silver_wolf', '*')),
    '流萤': [os.path.join(A, 'avatars', 'flare.png')]
            + glob.glob(os.path.join(A, 'chibi', '*Firefly*.png'))
            + glob.glob(os.path.join(A, 'stickers', 'firefly', '*'))
            + glob.glob(os.path.join(A, 'stickers', '流萤', '*')),
    '凯尔希': [os.path.join(A, 'avatars', 'kelsier.png'),
               os.path.join(A, 'chibi', '头像 凯尔希.png')]
              + glob.glob(os.path.join(A, 'stickers', 'kelsier', '*')),
    '普瑞赛斯': [os.path.join(A, 'avatars', 'puresis.png')]
                + glob.glob(os.path.join(A, 'stickers', 'puresis', '*')),
}


def hue_name(h):
    """色调 → 中文名"""
    if h < 0.03 or h >= 0.97:
        return '红'
    if h < 0.08:
        return '橙红'
    if h < 0.13:
        return '橙'
    if h < 0.20:
        return '黄'
    if h < 0.30:
        return '黄绿'
    if h < 0.45:
        return '绿'
    if h < 0.55:
        return '青绿'
    if h < 0.62:
        return '青'
    if h < 0.72:
        return '蓝'
    if h < 0.80:
        return '紫蓝'
    if h < 0.90:
        return '紫'
    return '品红'


def collect(paths):
    counter = Counter()
    used = 0
    for p in paths:
        if not p.lower().endswith(('.png', '.jpg', '.jpeg', '.webp')):
            continue
        try:
            im = Image.open(p).convert('RGBA')
        except Exception:
            continue
        used += 1
        # 缩到小图加速; 量化到 12 色 (RGBA 需用 FASTOCTREE)
        im = im.resize((160, 160))
        q = im.quantize(colors=12, method=Image.FASTOCTREE)
        for r, g, b, a in q.convert('RGBA').getdata():
            if a < 160:
                continue
            h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if s < 0.18 or v < 0.10 or v > 0.97:
                continue  # 滤掉近黑白灰
            # 低饱和暗色降权
            weight = s * (1.0 if s >= 0.35 else 0.5)
            counter[(r // 8 * 8, g // 8 * 8, b // 8 * 8)] += weight
    return counter, used


def main():
    for persona, paths in PERSONAS.items():
        counter, used = collect(paths)
        total = sum(counter.values()) or 1
        print(f'\n==== {persona}  (采样图 {used} 张) ====')
        for (r, g, b), w in counter.most_common(8):
            h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            print(f'  #{r:02x}{g:02x}{b:02x}  {w / total * 100:5.1f}%  '
                  f'{hue_name(h)}  s={s:.2f} v={v:.2f}')


if __name__ == '__main__':
    main()
