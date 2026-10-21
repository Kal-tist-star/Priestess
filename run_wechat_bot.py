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

# 生活时钟的轮询节拍。与桌面端 main_window 的 `_life_timer` 同一个数:
# 60 秒只是"多久问一次到点没有", 真正该不该推进由 LifeClock.due() 按
# last_sim + 25±8 分钟抖动算 —— 所以这里放大到 300 秒也不会让她过得慢,
# 只会让她"被想起来"的时间点粗一点。
LIFE_POLL_SEC = 60


async def _life_loop(chat_manager, persona_name: str):
    """无头进程里的生活时钟。

    为什么要它: 桌面端关掉之后, 如果只剩这支桥接在跑, 那她的生活就停在
    "上一次开桌面端"的时刻。A 线的立论是"她有自己的时钟", 而时钟不能
    只在看得见的窗口里走。
    """
    from src.services.life_clock import LifeClock

    clock = LifeClock(chat_manager, persona_name)
    try:
        produced = await clock.catch_up()
        if produced:
            log.info("生活时钟补算了 %d 条离线经历", len(produced))
    except Exception as exc:
        log.warning("生活时钟首次补算失败(不影响聊天): %s", exc)

    while True:
        await asyncio.sleep(LIFE_POLL_SEC)
        try:
            if not clock.due():
                continue
            produced = await clock.tick()
            if produced:
                log.info("生活时钟推进: %s", produced[-1].text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # 生活推进失败绝不能把桥接拖死 —— 说不了话比"她今天没动"严重得多
            log.warning("生活时钟推进失败: %s", exc)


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

    # 生活时钟（A 线 P1）。与桌面端 main_window 的 `_start_life_clock` 同一套：
    # 先 catch_up 补算离线空白，再按 due() 轮询。**必须与桥接并发跑**，不能
    # 等 bot.run() 结束 —— 它是常驻循环，永远不结束。
    life_task = None
    try:
        life_task = asyncio.ensure_future(
            _life_loop(bot._chat_manager, args.persona)
        )
        print("[3/4] 生活时钟已接入")
    except Exception as exc:
        print(f"[WARN] 生活时钟未启动(不影响聊天): {exc}")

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
    finally:
        if life_task is not None:
            life_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已退出")
