"""普瑞赛斯 微信桥接启动器

将 AI 人设接入个人微信，与桌面端共享聊天记录和记忆。

前置条件：
  1. 微信版本 8.0.7+，已启用 ClawBot 插件（我 -> 设置 -> 插件 -> ClawBot）
  2. config/settings.json 中已配置 DeepSeek API Key

用法：
  python run_wechat_bot.py
  python run_wechat_bot.py --persona 银狼
  python run_wechat_bot.py --persona 流萤
"""

import sys
import os
import argparse
import asyncio
import logging
import traceback

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("WechatLauncher")


async def main():
    print("\n=== 普瑞赛斯微信桥接 v1.0 ===\n")

    parser = argparse.ArgumentParser(description="普瑞赛斯微信桥接")
    parser.add_argument(
        "--persona", "-p",
        default="银狼",
        help="AI persona name (default: 银狼)",
    )
    args = parser.parse_args()

    print(f"[1/4] 人设: {args.persona}")

    # 初始化桥接
    print("[2/4] 初始化 ChatManager...")
    try:
        from src.services.wechat_bot import WechatBot
        bot = WechatBot(persona_name=args.persona)
        print("[2/4] ChatManager 初始化完成")
    except Exception as e:
        print(f"[ERROR] ChatManager 初始化失败: {e}")
        traceback.print_exc()
        return

    # 连接微信
    print("[3/4] 连接微信 iLink...")
    try:
        await bot.run()
    except KeyboardInterrupt:
        print("\n[4/4] 收到中断信号，已退出")
        bot.stop()
    except Exception as e:
        print(f"[ERROR] 运行异常: {e}")
        traceback.print_exc()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已退出")
