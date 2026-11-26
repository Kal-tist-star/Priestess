#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 dsh-pet 的 VP9-alpha webm 全量抽成 PNG 帧序列（保持原速所需的全帧）

为什么要全帧
------------
旧版每动作只抽了 32 帧（webm 共 241 帧），却仍按 24fps 播 —— 相当于 7.5 倍速。
本脚本按 1:1 抽全帧，播放端保持 24fps 就与 dsh-pet 完全同速。

取景规则（与历史帧一致）
------------------------
同一个动作内**所有帧共用一个 crop 框与缩放**：先扫全片 alpha 的并集包围盒，
再等比缩放到 CANVAS，居中贴到透明画布上。逐帧各自取景会让角色一跳一跳。

用法
----
    python scripts/extract_pet_frames.py 写代码 吃白饭        # 指定动作
    python scripts/extract_pet_frames.py --all               # 全部 106 个
    python scripts/extract_pet_frames.py --all --out D:\\x   # 换输出根目录
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

WEBM_DIR = Path(r"C:\Users\panda\.dsh\profiles\desktop\node_modules\dsh-pet\assets\webm")
OUT_ROOT = Path(__file__).resolve().parent.parent / "assets" / "pet" / "dafeiyu"
CANVAS = 256
ALPHA_ON = 32          # 认为"有像素"的 alpha 阈值
PAD = 3                # 包围盒外留白，避免描边被切


def find_ffmpeg() -> str:
    """优先 PATH，其次项目记忆里那个自带完整版"""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for p in (r"F:\ffmpeg-8.1-full_build\bin\ffmpeg.exe",
              r"C:\ffmpeg\bin\ffmpeg.exe"):
        if Path(p).is_file():
            return p
    raise SystemExit("找不到 ffmpeg.exe")


def decode_frames(ffmpeg: str, webm: Path, tmp: Path) -> list[Path]:
    """webm → 临时目录里的 RGBA PNG 序列；返回排好序的路径

    `-c:v libvpx-vp9` 必须显式给：默认解码路径会丢掉 VP9 的 alpha 边数据，
    输出只会得到 yuv420p 的黑底三通道图。
    """
    for old in tmp.glob("*.png"):
        old.unlink()
    cmd = [ffmpeg, "-v", "error", "-c:v", "libvpx-vp9", "-i", str(webm),
           "-pix_fmt", "rgba", "-vsync", "0", str(tmp / "src_%04d.png")]
    subprocess.run(cmd, check=True)
    files = sorted(tmp.glob("src_*.png"))
    if not files:
        raise RuntimeError(f"{webm.name}: 一帧都没解出来")
    return files


def union_box(files: list[Path]) -> tuple[int, int, int, int]:
    """全片 alpha 并集包围盒 (y0, y1, x0, x1)，两端都含"""
    y0 = x0 = 10 ** 9
    y1 = x1 = -1
    for f in files:
        im = cv2.imread(str(f), cv2.IMREAD_UNCHANGED)
        if im is None or im.ndim < 3 or im.shape[2] < 4:
            continue
        ys, xs = np.where(im[:, :, 3] > ALPHA_ON)
        if len(ys) == 0:
            continue
        y0, y1 = min(y0, int(ys.min())), max(y1, int(ys.max()))
        x0, x1 = min(x0, int(xs.min())), max(x1, int(xs.max()))
    if y1 < 0:
        raise RuntimeError("全片都找不到不透明像素")
    return y0, y1, x0, x1


def extract_one(ffmpeg: str, name: str, out_root: Path, keep_old_dir: bool = False) -> tuple[int, int]:
    """抽一个动作；返回 (帧数, 缩放比)"""
    webm = WEBM_DIR / f"{name}.webm"
    if not webm.is_file():
        raise SystemExit(f"没有这个视频: {webm}")
    dst = out_root / name
    tmp = Path(tempfile.mkdtemp(prefix="petframes_", dir=r"D:\AI\tmp" if Path(r"D:\AI\tmp").is_dir() else None))
    try:
        files = decode_frames(ffmpeg, webm, tmp)
        y0, y1, x0, x1 = union_box(files)
        h, w = y1 - y0 + 1, x1 - x0 + 1
        y0, x0 = max(0, y0 - PAD), max(0, x0 - PAD)
        h, w = h + 2 * PAD, w + 2 * PAD
        scale = CANVAS / max(h, w)

        if dst.exists() and not keep_old_dir:
            for old in dst.glob("frame_*.png"):
                old.unlink()
        dst.mkdir(parents=True, exist_ok=True)

        ox = (CANVAS - int(round(w * scale))) // 2
        oy = (CANVAS - int(round(h * scale))) // 2
        n = 0
        for i, f in enumerate(files):
            im = cv2.imread(str(f), cv2.IMREAD_UNCHANGED)
            if im is None or im.shape[2] < 4:
                raise RuntimeError(f"{name}: 第 {i} 帧没有 alpha 通道")
            crop = im[y0:y0 + h, x0:x0 + w]
            nh, nw = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
            zoomed = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
            canvas = np.zeros((CANVAS, CANVAS, 4), np.uint8)
            canvas[oy:oy + nh, ox:ox + nw] = zoomed
            ok, buf = cv2.imencode(".png", canvas)
            if not ok:
                raise RuntimeError(f"{name}: 第 {i} 帧编码失败")
            (dst / f"frame_{i:03d}.png").write_bytes(buf.tobytes())
            n += 1
        return n, scale
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*", help="动作名（不带 .webm）")
    ap.add_argument("--all", action="store_true", help="全部 webm")
    ap.add_argument("--out", default=str(OUT_ROOT))
    args = ap.parse_args()

    ffmpeg = find_ffmpeg()
    out_root = Path(args.out)
    names = [p.stem for p in sorted(WEBM_DIR.glob("*.webm"))] if args.all else args.names
    if not names:
        ap.error("给动作名，或 --all")

    print(f"ffmpeg = {ffmpeg}\n输出根目录 = {out_root}\n共 {len(names)} 个动作")
    total = 0
    for k, name in enumerate(names, 1):
        try:
            n, scale = extract_one(ffmpeg, name, out_root)
            total += n
            print(f"[{k}/{len(names)}] {name}: {n} 帧, scale={scale:.3f}")
        except Exception as exc:  # noqa: BLE001 —— 单个失败不该中断全量
            print(f"[{k}/{len(names)}] {name}: 失败 {exc}", file=sys.stderr)
    print(f"完成：{total} 帧")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
