"""表情包安装助手 — 帮助用户安装星穹铁道官方表情包

用法：
  python scripts/install_stickers.py

功能：
  1. 创建表情包目录结构
  2. 从 URL 下载表情包
  3. 从文件夹批量导入表情包
  4. 自动重命名和分类

表情包来源：
  - 米游社 (HoYoLab) 官方表情包
  - 游戏内截图
  - 官方社交媒体
"""

import os
import sys
import json
import shutil
import urllib.request
import re
from pathlib import Path

# 项目根目录
ROOT = Path(__file__).parent.parent
STICKERS_DIR = ROOT / "assets" / "stickers"

# 支持的情绪标签
EMOTION_TAGS = {
    "happy": "开心/笑/点赞",
    "smug": "得意/酷/不屑",
    "thinking": "思考/疑惑/犹豫",
    "surprised": "惊讶/震惊/呆住",
    "angry": "生气/愤怒/烦躁",
    "sad": "难过/伤心/哭",
    "shy": "害羞/脸红/紧张",
    "love": "心动/喜欢/爱",
    "greet": "打招呼/你好",
    "bye": "再见/拜拜",
    "sleep": "困了/晚安",
    "eat": "吃东西/饿了",
    "play": "玩游戏",
    "fight": "战斗/加油",
    "dead": "倒了/输了",
    "laugh": "大笑/笑死",
    "cool": "厉害/帅",
    "doubt": "质疑/不信",
    "plead": "求求/拜托",
    "proud": "骄傲/自豪",
}


def create_directories():
    """创建表情包目录"""
    dirs = ["silver_wolf", "firefly", "kafka", "seele", "bronya"]
    for d in dirs:
        path = STICKERS_DIR / d
        path.mkdir(parents=True, exist_ok=True)
        print(f"  ✓ {path}")
    print()


def download_from_url(url: str, persona: str, tag: str, filename: str = None):
    """从 URL 下载单个表情包

    Args:
        url: 图片 URL
        persona: 人设目录名 (silver_wolf, firefly, etc.)
        tag: 情绪标签 (happy, smug, etc.)
        filename: 文件名（可选，默认用 tag.png）
    """
    if not filename:
        filename = f"{tag}.png"

    target_dir = STICKERS_DIR / persona
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename

    try:
        print(f"  下载: {url[:60]}...")
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
            with open(target_path, 'wb') as f:
                f.write(data)
            print(f"  ✓ 已保存: {target_path} ({len(data)} bytes)")
            return True
    except Exception as e:
        print(f"  ✗ 下载失败: {e}")
        return False


def batch_download(urls: list, persona: str, tag: str):
    """批量下载同一标签的表情包

    Args:
        urls: URL 列表
        persona: 人设目录名
        tag: 情绪标签
    """
    print(f"\n批量下载 [{tag}] 表情包到 {persona}/:")
    success = 0
    for i, url in enumerate(urls):
        filename = f"{tag}_{i+1}.png" if i > 0 else f"{tag}.png"
        if download_from_url(url, persona, tag, filename):
            success += 1
    print(f"  完成: {success}/{len(urls)} 个下载成功")


def import_from_folder(source_dir: str, persona: str, auto_tag: bool = True):
    """从文件夹导入表情包

    Args:
        source_dir: 源文件夹路径
        persona: 人设目录名
        auto_tag: 是否自动根据文件名推断标签
    """
    source = Path(source_dir)
    if not source.exists():
        print(f"  ✗ 目录不存在: {source}")
        return

    target_dir = STICKERS_DIR / persona
    target_dir.mkdir(parents=True, exist_ok=True)

    images = list(source.glob("*.png")) + list(source.glob("*.jpg")) + list(source.glob("*.gif"))
    print(f"\n从 {source} 导入 {len(images)} 个表情包到 {persona}/:")

    for img in images:
        if auto_tag:
            # 尝试从文件名推断标签
            stem = img.stem.lower()
            tag = None
            for t in EMOTION_TAGS:
                if t in stem:
                    tag = t
                    break
            if tag:
                # 计算序号
                existing = list(target_dir.glob(f"{tag}*"))
                idx = len(existing) + 1
                new_name = f"{tag}_{idx}.png" if idx > 1 else f"{tag}.png"
            else:
                new_name = img.name
        else:
            new_name = img.name

        target = target_dir / new_name
        shutil.copy2(img, target)
        print(f"  ✓ {img.name} -> {new_name}")

    print(f"  完成: 导入 {len(images)} 个表情包")


def show_status():
    """显示当前表情包状态"""
    print("\n📊 当前表情包状态:")
    print("-" * 40)

    # 内置表情包
    chibi_dir = ROOT / "assets" / "chibi"
    builtin_count = len(list(chibi_dir.glob("*.png"))) if chibi_dir.exists() else 0
    print(f"  内置 (PPG): {builtin_count} 个")

    # 官方表情包
    if STICKERS_DIR.exists():
        for persona_dir in sorted(STICKERS_DIR.iterdir()):
            if not persona_dir.is_dir():
                continue
            images = list(persona_dir.glob("*.png")) + list(persona_dir.glob("*.jpg"))
            if images:
                tags = set()
                for img in images:
                    tag = re.sub(r'_\d+$', '', img.stem.lower())
                    tags.add(tag)
                print(f"  {persona_dir.name}: {len(images)} 个 ({len(tags)} 种情绪)")
    print()


def show_guide():
    """显示安装指南"""
    print("""
╔══════════════════════════════════════════════════════════════╗
║            星穹铁道表情包安装助手                              ║
╚══════════════════════════════════════════════════════════════╝

📋 安装步骤:

1. 下载官方表情包:
   - 米游社 (miyoushe.com) → 星穹铁道 → 表情包
   - 游戏内截图（聊天界面的表情包）
   - 官方微博/B站账号

2. 把图片放到对应目录:
   assets/stickers/
   ├── silver_wolf/   ← 银狼表情包
   ├── firefly/       ← 流萤表情包
   ├── kafka/         ← 卡芙卡表情包（可选）
   └── ...

3. 文件命名规则:
   用情绪标签命名，如: happy.png, smug.png, angry.png
   同标签多个: happy.png, happy_2.png, happy_3.png

🏷️ 支持的情绪标签:
""" + "\n".join(f"   {tag:12s} — {desc}" for tag, desc in EMOTION_TAGS.items()) + """

💡 快捷方法:
   - 运行此脚本后选择 "从文件夹导入"
   - 或直接把图片拖到对应目录

🔗 官方表情包来源:
   - 米游社: https://www.miyoushe.com/
   - 星穹铁道官网: https://sr.mihoyo.com/
   - HoYoLAB: https://www.hoyolab.com/
""")


def interactive_mode():
    """交互模式"""
    while True:
        print("\n" + "=" * 50)
        print("🎭 表情包安装助手")
        print("=" * 50)
        print("1. 创建目录结构")
        print("2. 从文件夹导入表情包")
        print("3. 从 URL 下载表情包")
        print("4. 查看当前状态")
        print("5. 查看安装指南")
        print("0. 退出")
        print()

        choice = input("请选择 (0-5): ").strip()

        if choice == "0":
            break
        elif choice == "1":
            print("\n创建目录结构:")
            create_directories()
        elif choice == "2":
            source = input("\n源文件夹路径: ").strip()
            persona = input("人设 (silver_wolf/firefly/kafka): ").strip()
            if source and persona:
                import_from_folder(source, persona)
        elif choice == "3":
            url = input("\n图片 URL: ").strip()
            persona = input("人设 (silver_wolf/firefly): ").strip()
            tag = input("情绪标签 (happy/smug/thinking/...): ").strip()
            if url and persona and tag:
                download_from_url(url, persona, tag)
        elif choice == "4":
            show_status()
        elif choice == "5":
            show_guide()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        # 命令行模式
        if sys.argv[1] == "init":
            create_directories()
        elif sys.argv[1] == "status":
            show_status()
        elif sys.argv[1] == "guide":
            show_guide()
        elif sys.argv[1] == "import" and len(sys.argv) >= 4:
            import_from_folder(sys.argv[2], sys.argv[3])
        else:
            print("用法:")
            print("  python install_stickers.py          # 交互模式")
            print("  python install_stickers.py init      # 创建目录")
            print("  python install_stickers.py status    # 查看状态")
            print("  python install_stickers.py guide     # 安装指南")
            print('  python install_stickers.py import <目录> <人设>  # 导入')
    else:
        interactive_mode()
