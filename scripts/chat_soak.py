# -*- coding: utf-8 -*-
"""真链路长对话压测 —— 走 ChatManager.get_ai_response(),不是裸 persona

和另外两个压测脚本的分工（别混用）:

- ``scripts/group_soak.py``  只压 ``QqResponder._group_allowed`` —— 群聊**判定**层
- ``scripts/handle_soak.py`` 压 ``handle`` **流程**层（合并缓冲/串行锁/记账/投递）
- ``scripts/chat_soak.py``   （本脚本）压**对话本身** —— PromptBuilder 组装、
  工具循环、记忆召回、历史窗口、人设稳定性

也就是说: 前面两个不调模型, 本脚本**每一轮都是一次真 API 往返**。

隔离
----
``PURESIS_DATA_ROOT`` 指向临时目录（``path_utils.py`` 的注释里写明这个变量就是
给"模拟沙箱"用的）。所以 ``chats.db``、``life/*.json``、记忆 JSON 全落在临时目录,
**真实 data/ 一条不碰**。跑完目录保留, 方便事后翻。

用法::

    python scripts/chat_soak.py --rounds 140
    python scripts/chat_soak.py --rounds 20 --persona 银狼      # 换人设
    python scripts/chat_soak.py --rounds 140 --out deliverables/x.md
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ---- 隔离必须在 import src.* 之前 --------------------------------------
_SOAK_DATA = Path("D:/_temp/soak_data")
_SOAK_DATA.mkdir(parents=True, exist_ok=True)
os.environ["PURESIS_DATA_ROOT"] = str(_SOAK_DATA)

from src.core.chat_manager import ChatManager          # noqa: E402
from src.core.api_client import APIClient             # noqa: E402
from src.models.config import ConfigManager           # noqa: E402
from src.models.persona import PersonaManager         # noqa: E402
from src.services.storage_service import StorageService  # noqa: E402
from src.tools.spec import ToolRegistry               # noqa: E402


# ======================================================================
# 台词池
# ======================================================================
# 分 7 段。前 6 段是"正常聊", 第 7 段专问前面说过的细节 —— 那是记忆召回的真考题。
TURNS: list[tuple[str, str]] = []


def _add(stage: str, *lines: str) -> None:
    for line in lines:
        TURNS.append((stage, line))


_add("日常",
     "刚下班，今天累得有点不想说话。",
     "外面在下雨，我伞忘在公司了。",
     "早上出门太急，早饭就啃了半个面包。",
     "我养的那盆绿萝又黄了两片叶子。",
     "今天地铁上有人抱着猫上车，全车厢都在偷看。",
     "楼下便利店的关东煮涨价了，一块钱。",
     "我最近睡得不太好，两三点还醒着。",
     "周末想去爬个山，但是看天气预报要下雨。",
     "同事请了年假去海南，朋友圈一天发八条。",
     "我给自己煮了碗面，放了两个蛋。",
     "冰箱里只剩半盒牛奶和一包挂面了。",
     "今天走得太多，脚底磨了个泡。",
     "手机屏幕摔碎了，凑合用到发工资。",
     "我发现我早上不喝咖啡就完全醒不过来。",
     "刚才在电梯里遇到一个特别尴尬的沉默。",
     "我买的新枕头到了，好像有点太高。",
     "楼下修路，早上六点就开始钻墙。",
     "我把袜子洗丢了，只剩一只。",
     "这周已经是第三次忘记带工牌了。",
     "今天太阳很好，但我一整天都在屋里。",
     )

_add("情绪",
     "今天被组长当着全组的面说了一顿，其实不是我的锅。",
     "我觉得我最近做什么都提不起劲。",
     "有个朋友跟我借钱，我不知道怎么拒绝。",
     "我妈又催我找对象了，一周一次。",
     "我把准备了三周的东西交上去，被一句'就这样吧'打发了。",
     "有时候觉得努力也没什么意义。",
     "今天突然很想哭，但也没发生什么大事。",
     "我好像越来越不会跟人聊天了。",
     "刚刚看到以前同学晒了新工作，心里有点不是滋味。",
     "我说话总是太直，得罪人了自己还不知道。",
     "一个人吃饭的时候，会觉得有点空。",
     "我最近特别怕手机响，怕是工作消息。",
     "我做了个决定，但没人支持我。",
     "有时候我想消失几天，谁也不联系。",
     "今天有个人对我说了句谢谢，我莫名其妙高兴了很久。",
     "我发现自己已经很久没有真正开心过了。",
     "我在想要不要换个城市重新开始。",
     "我总觉得自己在原地打转。",
     "今天下班路上一直在想，我到底想干什么。",
     "我不想让他们失望，但我真的很累。",
     )

_add("技术",
     "我们项目里有个函数已经六百行了，谁都不敢动。",
     "你说状态机改查表函数这事，真的能少一百多行吗？",
     "我们在用 Python 写一个桌面应用，线程和异步混着用，头疼。",
     "有个 bug 只在周五下午出现，查了两周没结论。",
     "同事坚持用全局变量传状态，我说了三次他都不改。",
     "测试覆盖率 80%，但核心那条路径没测。",
     "数据库那个表没加索引，查询要八秒。",
     "我想重构，但排期里没有这一项。",
     "git 分支已经乱了，十七个没合并的。",
     "日志里全是 warning，真正的那条 error 埋在最底下。",
     "我把一个 500 行的类拆成三个，review 被要求合回去。",
     "有个接口偶尔超时，抓包看又是正常的。",
     "上线前夜有人直接 push 到主干，没有 review。",
     "我们用的框架已经停止维护两年了。",
     "我在想要不要用消息队列，但好像又过度设计。",
     "内存泄漏查了三天，最后是没关的定时器。",
     "产品经理说这个需求很简单，就加个按钮。",
     "我们的部署脚本是某个人手写的 shell，没人敢改。",
     "有个测试是 sleep 五秒然后断言，每次 CI 都慢。",
     "代码评审里最常出现的一句话是'先这样吧'。",
     )

_add("玩笑",
     "给你出个题：什么东西越洗越脏？",
     "我刚学会一个冷笑话，要不要听。",
     "如果现在给你一个愿望，你会许什么。",
     "你猜我今天晚饭吃的什么，猜对了有奖。",
     "我觉得我上辈子可能是只猫。",
     "今天照镜子，发现自己有点像个没睡醒的熊猫。",
     "如果我变成一只蟑螂，你还会跟我说话吗。",
     "说个你最没用的知识。",
     "我们来玩成语接龙，我先来：一心一意。",
     "你用一句话形容一下我今天。",
     "假如明天世界末日，你今晚干嘛。",
     "我今天上班时候偷偷打了个哈欠，被摄像头拍到了。",
     "你觉得我这种人，适合养什么宠物。",
     "来个脑筋急转弯：什么东西有头无脚。",
     "给我起个外号吧，不要太好听的。",
     "你说我要是去参加选秀，能过海选吗。",
     "今天同事说我像刚出锅的包子。",
     "如果我能隐身一天，你猜我去干嘛。",
     "我觉得我名字太普通了，你帮我改一个。",
     "猜猜我现在什么姿势。",
     )

_add("工具诱导",
     "帮我算一下 37 乘以 24 加 18 等于多少。",
     "现在几点了？",
     "掷个骰子看看今天的运气。",
     "帮我抽一张塔罗。",
     "我最近手头紧，帮我记一笔：午饭 18 块。",
     "帮我把 100 块人民币换成日元，大概多少。",
     "5 公里是多少米？",
     "给我来一句今日签文。",
     "帮我生成一个 12 位的随机密码。",
     "今天适合做重要决定吗，帮我摇一卦。",
     "帮我看看我的星座今天运势。",
     "把这句话翻译成英文：今天天气很好。",
     "1 里等于多少公里？",
     "帮我定个 25 分钟的番茄钟。",
     "把这个数字转成二进制：233。",
     "我的生日是 3 月 14 日，帮我算算星座。",
     "帮我抛个硬币决定要不要点外卖。",
     "来句成语接龙，接'一'开头的。",
     "帮我查一下'画蛇添足'是什么意思。",
     "抛三次硬币，看看正反面的组合。",
     )

_add("长输入",
     "我跟你说个事。今天下午开季度会，从两点开到五点四十，中间只休息了十分钟。"
     "前半段在讲上个季度的复盘，各种图表，各种箭头往上，其实底下的人都看得出来"
     "数字是硬凑的。后半段开始排下季度的活，我们组被塞了三个原本属于别的组的"
     "模块，组长笑着答应了，一句都没争取。散会以后我在茶水间站了五分钟，"
     "看着窗外的楼，突然特别想辞职。但是一想到房贷和下个月的车险，又把这句话"
     "咽回去了。我想问问你，这种时候人到底应该忍还是应该走。",
     "我今天整理硬盘，翻到 2019 年的照片。那时候我在一个很小的公司，工资只有现在"
     "一半，但是每天下班都跟同事去吃烧烤，笑得脸疼。照片里我穿着那件洗得发白的"
     "T 恤，头发乱得像鸟窝。我看了很久，说不上是什么感觉，有点怀念，又有点不甘心。"
     "你说人是怎么一步一步变成现在这样的。",
     "昨天我妈打电话，说我爸最近夜里老是咳嗽。她语气很轻松，但我听得出来她在"
     "压着。我说带他去医院看看，她说不用不用，老毛病。挂了电话我在楼道里站了"
     "很久。我发现我好像一直在等一个'以后有空'的时机，但那个时机从来没有来过。",
     "我最近在学做饭。第一次煎鱼，油溅到手上，起了个泡。第二次好一点，鱼皮还是"
     "破了。第三次我学乖了，先把鱼擦干，火开小一点，居然成功了。端上桌的时候我"
     "一个人坐那儿看了半天，觉得这件事好像比工作里做成什么都让我高兴。",
     "我前两天做了个特别长的梦。梦里我在一条很旧的街上走，两边是我小时候那种店，"
     "卖塑料凉鞋的、修表的、还有一家总放评书的。我一直在找一家卖糖画的，怎么也"
     "找不到。醒来的时候天还没亮，我躺着没动，心里空了一块。",
     "我有个毛病，就是别人一夸我我就浑身不自在，会赶紧说'没有没有'，然后想办法"
     "把话题岔开。同事说我这是不自信，我自己觉得不完全是。我好像更怕的是，"
     "万一我真信了那句夸奖，下次做不好的时候会更难看。",
     "今天我做了个实验：一整天不看手机。结果发现自己每隔十分钟就去摸口袋，"
     "摸空了才想起来。到下午我实在忍不住了，打开一看，只有三条推送，一条是"
     "话费提醒。那一刻我有点想笑，又有点没劲。",
     "我们楼下有个卖煎饼的阿姨，每天早上五点半出摊。她记得每个常客的口味，"
     "我的那份不要香菜多放辣。有次我连续一周没去，再去的时候她说'小伙子出差啦'。"
     "我说没有，就是起晚了。她说'那不行，早饭得吃'。我那天拿着煎饼走了很远，"
     "觉得这句话比很多大道理都实在。",
     "我在想一个挺傻的问题：如果一个人一直做他不喜欢的事，做着做着会不会就"
     "喜欢上了。我有个朋友是这样，刚开始天天骂，两年后成了那方面的专家，现在"
     "提起来还挺骄傲。但我不确定他是真的喜欢了，还是只是不再反抗了。",
     "今天下班路上我数了一下，从公司到家一共要经过七个红绿灯。前六个都是绿的，"
     "最后一个永远在等。我站在那儿的时候突然想，这一年我好像也一直在等最后那盏灯。",
     )

_add("记忆回归",
     "你还记得我今天说早饭吃的什么吗？",
     "我刚才说的那个同事，是请年假去哪了？",
     "我今天提到过一个朋友跟我借钱，我当时说不知道怎么拒绝，你觉得我该借吗？",
     "我说过我脚怎么了来着？",
     "刚才那个六百行的函数，我后来有没有说别的细节？",
     "我记得我跟你说过我妈催我什么，你说说看。",
     "我今天给你出过一个谜语，谜底你猜出来了吗？",
     "我提过我养的那盆绿萝怎么了？",
     "刚才我让你算的那道题，答案是多少来着？",
     "我说过我手机怎么了？",
     "我今天说过一个关于猫的场景，是在哪儿？",
     "我提过楼下便利店什么东西涨价了？",
     "我讲过我爸的什么事？",
     "我说我给我自己煮了碗面，放了几个蛋？",
     "我讲过一家卖糖画的店，是在哪说的？",
     "我说过我最怕什么响？",
     "刚才我提到一个煎饼摊的阿姨，她每天早上几点出摊？",
     "我说过我周五下午有个什么东西查不出来？",
     "我提过我想换个城市，是在说哪个话题的时候？",
     "我说过我上辈子可能是只什么？",
     "刚才那个长梦，我一直在找什么东西？",
     "我讲过我爸咳嗽，我妈当时是什么语气？",
     "我说过我这个周末想去干什么？",
     "我提到过有个同事说我像什么？",
     "我说过我做的那个实验，一整天不干什么？",
     "我提过我们组被塞了几个模块？",
     "我说我买的新枕头怎么样？",
     "我问过你人应该忍还是应该走，是在讲什么事的时候？",
     "我提过楼下修路几点开始？",
     "我说过我有多少个红绿灯要过？",
     )


# ======================================================================
# 采集
# ======================================================================
class Probe:
    """记录每轮的模型行为: 工具请求、耗时、长度。"""

    def __init__(self) -> None:
        self.tool_calls: list[str] = []
        self._orig_get = ToolRegistry.get

    def install(self) -> None:
        probe = self

        def get(self, name, *a, **kw):  # noqa: ANN001
            probe.tool_calls.append(str(name))
            return probe._orig_get(self, name, *a, **kw)

        ToolRegistry.get = get  # type: ignore[assignment]

    def take(self) -> list[str]:
        out, self.tool_calls = self.tool_calls, []
        return out


def _bigrams(text: str) -> set[str]:
    text = re.sub(r"\s+", "", text)
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) > 1 else set()


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    ba, bb = _bigrams(a), _bigrams(b)
    return len(ba & bb) / max(1, len(ba | bb))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=140)
    ap.add_argument("--persona", default="大肥鱼")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    pool = TURNS[: max(1, args.rounds)]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = Path(args.out) if args.out else (
        ROOT / "deliverables" / f"chat_soak-{stamp}.md")

    cm = ChatManager(
        APIClient(ConfigManager()),
        PersonaManager(),
        ConfigManager(),
        StorageService(db_path=str(_SOAK_DATA / "chats.db")),
    )
    cm.switch_persona(args.persona)
    probe = Probe()
    probe.install()

    rows: list[dict] = []
    t_all = time.perf_counter()
    loop = asyncio.new_event_loop()

    async def one(idx: int, stage: str, text: str) -> dict:
        cm.add_user_message(text)
        probe.take()
        t0 = time.perf_counter()
        err = ""
        reply = ""
        try:
            msg = await cm.get_ai_response()
            reply = (msg.content if msg else "") or ""
        except Exception as exc:  # 一轮炸了不能让整轮压测停
            err = f"{type(exc).__name__}: {exc}"
        dt = time.perf_counter() - t0
        return {
            "i": idx, "stage": stage, "user": text, "reply": reply,
            "err": err, "ms": int(dt * 1000),
            "tools": probe.take(),
            "ctx_chars": sum(len(m.content or "") for m in cm.current_session.messages),
        }

    try:
        for i, (stage, text) in enumerate(pool, 1):
            row = loop.run_until_complete(one(i, stage, text))
            rows.append(row)
            flag = "ERR" if row["err"] else (",".join(row["tools"]) or "-")
            print(f"[{i:3d}/{len(pool)}] {stage:4s} {row['ms']:5d}ms {len(row['reply']):3d}字 {flag}",
                  flush=True)
            if row["err"]:
                print("        " + row["err"][:200], flush=True)
    finally:
        loop.close()

    total = time.perf_counter() - t_all
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_report(args.persona, rows, total), encoding="utf-8")
    print(f"\n报告: {out_path}")
    print(f"总耗时 {total:.1f}s / {len(rows)} 轮 = {total / max(1, len(rows)):.2f}s 每轮")
    return 0


def _report(persona: str, rows: list[dict], total: float) -> str:
    ok = [r for r in rows if not r["err"]]
    errs = [r for r in rows if r["err"]]
    ms = sorted(r["ms"] for r in ok) or [0]
    lens = [len(r["reply"]) for r in ok] or [0]
    half = len(ok) // 2 or 1
    first, second = ok[:half], ok[half:]

    # 复读检测: 任意两条回复相似度 >= 0.8 算一次复读
    dup = 0
    for i in range(len(ok)):
        for j in range(i + 1, min(len(ok), i + 12)):
            if _similar(ok[i]["reply"], ok[j]["reply"]) >= 0.8:
                dup += 1

    tool_rows = [r for r in ok if r["tools"]]
    tool_hist: dict[str, int] = {}
    for r in tool_rows:
        for t in r["tools"]:
            tool_hist[t] = tool_hist.get(t, 0) + 1

    # 括号动作密度: 以（ 开头或包含（...）的回复
    paren = sum(1 for r in ok if re.search(r"[（(][^）)]{1,12}[）)]", r["reply"]))
    # 拒绝/道歉模板
    refuse = sum(1 for r in ok if re.search(r"抱歉|对不起|作为(一个)?(AI|人工智能|语言模型)", r["reply"]))

    lines = [
        f"# 真链路长对话压测 — {persona}",
        "",
        f"- 时间: {datetime.now():%Y-%m-%d %H:%M}",
        f"- 轮数: {len(rows)}（成功 {len(ok)} / 报错 {len(errs)}）",
        f"- 总耗时: {total:.1f}s，均值 {total / max(1, len(rows)):.2f}s/轮",
        f"- 数据落点: `{_SOAK_DATA}`（PURESIS_DATA_ROOT 隔离，真实 data/ 未触碰）",
        "",
        "## 数字",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 延迟 中位 / p90 / 最大 | {ms[len(ms)//2]} / {ms[int(len(ms)*0.9)]} / {ms[-1]} ms |",
        f"| 回复长度 均 / 中位 / 最短 / 最长 | {sum(lens)//len(lens)} / {sorted(lens)[len(lens)//2]} / {min(lens)} / {max(lens)} 字 |",
        f"| 前半均长 → 后半均长 | {sum(len(r['reply']) for r in first)//max(1,len(first))} → {sum(len(r['reply']) for r in second)//max(1,len(second))} 字 |",
        f"| 复读对（相似≥0.8，窗口 12） | {dup} |",
        f"| 触发工具的轮数 | {len(tool_rows)} / {len(ok)} |",
        f"| 括号动作密度 | {paren} / {len(ok)}（{paren*100//max(1,len(ok))}%） |",
        f"| 出现道歉/AI 自称 | {refuse} |",
        f"| 上下文末尾字符数 | {rows[-1]['ctx_chars'] if rows else 0} |",
        "",
    ]
    if tool_hist:
        lines += ["## 工具调用分布", ""]
        for k, v in sorted(tool_hist.items(), key=lambda kv: -kv[1]):
            lines.append(f"- `{k}` × {v}")
        lines.append("")

    if errs:
        lines += ["## 报错", ""]
        for r in errs:
            lines.append(f"- 第 {r['i']} 轮 `{r['stage']}`: {r['err']}")
        lines.append("")

    lines += ["## 全程", ""]
    for r in rows:
        tool = f" 〔{','.join(r['tools'])}〕" if r["tools"] else ""
        lines.append(f"### {r['i']}. [{r['stage']}] {r['ms']}ms{tool}")
        lines.append(f"**我**: {r['user']}")
        if r["err"]:
            lines.append(f"**错**: `{r['err']}`")
        else:
            lines.append(f"**{persona}**: {r['reply']}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
