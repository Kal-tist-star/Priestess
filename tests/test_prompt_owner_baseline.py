"""G-11 桌面端零回归门禁 —— 主人路径的系统提示必须逐字节不变

为什么需要这条门禁
------------------
B1 P1 要往 `PromptBuilder.build()` 加第 25 个参数 `contact_context`，并让
`service_getters` 的关系/画像/情景记忆按「角色 × 联系人」两级键实例化。
这是整个 B1 里**唯一会改到桌面端每天在跑那条路**的一期（P0 全程只增不改）。

规矩是「不传 contact_context 时走今天的代码路径，一个字都不变」。但"看代码觉得
没变"在历史上已经错过很多次（记忆链那几批的教训：字符串层全绿而渲染全错）。
所以这里不靠看：**拿改动前的代码生成一份快照，之后每次都要 `==` 它**。

为什么快照要冻结三个源
--------------------
`build()` 有三处不确定输入，不冻结的话快照会在无关的时间点自己变红：

1. **当前时间** —— `prompt_builder.py:166-171` 用 `datetime.now()` 算"今天/昨天/几天前"。
   冻结法：把模块级 `datetime` 换成固定子类（`build()` 里是 `from datetime import
   datetime`，所以换模块属性就是换它看到的那个名字）。
2. **实时信息** —— `prompt_builder.py:246-253` 从 `data/cache/realtime_info.json`
   读天气/热梗。天气每天变，**必须**替换成固定字符串。
3. **表情包指南** —— ``:255-261`` 扫 `assets/stickers/` 目录生成 tag 列表。
   P4 会往图库加 `stickers.json`，若不冻结，P4 一落地 G-11 就红 —— 而那是
   **预期内的新内容**，不是零回归被破坏。所以这里只钉住"这一段长什么样"。

前两条换成固定值不会掩盖零回归问题：`build()` 的拼接逻辑、段落顺序、换行数量
全都在断言范围内，被替换的只是外部数据源。

重新生成快照
------------
只在**明确要改基线**时（例如有意修改系统提示文案）：

    PURESIS_UPDATE_PROMPT_BASELINE=1 python -m pytest tests/test_prompt_owner_baseline.py

不带这个环境变量时门禁只读不写。**改动基线必须和改动理由一起提交**，否则这条
门禁就退化成"改坏了就重录一遍"。
"""

import os
from datetime import datetime
from pathlib import Path

import pytest

_SNAPSHOT = Path(__file__).parent / "snapshots" / "prompt_owner_baseline.txt"
_UPDATE = os.environ.get("PURESIS_UPDATE_PROMPT_BASELINE") == "1"

# 固定"现在" —— 2026-10-20 20:00:00（B1 P0 落地那天）
_FROZEN_NOW = datetime(2026, 10, 20, 20, 0, 0)
# 上次对话时间取 2 天前，走 "N天前" 那个分支
_LAST_MESSAGE_TIME = datetime(2026, 10, 18, 9, 30, 0)

# 被替换掉的外部数据源（内容随便写，只要稳定）
_FAKE_REALTIME = "## 实时信息\n- 当前天气: 测试市 20°C 晴"
_FAKE_STICKER = "## 表情包使用指南\n  [happy] — 开心/庆祝\n规则：每条消息最多1个。"


# ══════════════════════════════════════════════════════════
#  build() 会用到的假件（只实现被调用的那几个方法）
# ══════════════════════════════════════════════════════════

class _FakeMood:
    mood = "happy"

    def describe_for_prompt(self):
        return "## 你现在的心情\n心情不错"


class _FakeRelationship:
    def describe_for_prompt(self):
        return "## 你们的关系\n阶段: 朋友（亲密度 47/100）"

    def get_stage(self):
        return "friend"


class _FakeCurrentEmotion:
    discrete = "开心"


class _FakeEmotionTrend:
    current = _FakeCurrentEmotion()

    def get_prompt_text(self):
        return "## 用户的情感状态\n用户心情很好"


class _FakeEpisodic:
    def get_episodes_for_prompt(self, limit=3):
        return "## 你还记得这些事\n- 他提过要转行"


class _FakeMem:
    def build_context(self, persona_name, query=None):
        return "- 他喜欢火锅"


class _FakeUserProfile:
    def get_profile_text(self):
        return "## 关于他\n- 住在浦东"


class _FakeTopicChain:
    def get_context_text(self):
        return "## 当前话题\n在聊重构"


class _FakeCorrectionLearner:
    def get_prompt_text(self):
        return "## 你学到的教训\n- 别把 pt 当 px"


class _FakeRhythm:
    def get_prompt_text(self):
        return "## 对话节奏\n他喜欢短句"


class _FakeEmotionAnchor:
    def get_prompt_text(self, current_emotion=""):
        return f"## 情绪锚点\n现在是{current_emotion}"


class _FakePersonalityCore:
    def describe_for_prompt(self):
        return "## 你的性格内核\n嘴硬心软"


# ══════════════════════════════════════════════════════════
#  冻结与取样
# ══════════════════════════════════════════════════════════

def _freeze(monkeypatch):
    """把三个不确定源钉住，让 build() 变成纯函数"""
    import src.core.prompt_builder as pb
    from src.services import realtime_info, sticker_service

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return _FROZEN_NOW

    monkeypatch.setattr(pb, "datetime", _FrozenDatetime)
    monkeypatch.setattr(realtime_info, "get_realtime_service",
                        lambda: type("_RT", (), {"get_prompt_text": lambda self: _FAKE_REALTIME})())
    monkeypatch.setattr(sticker_service, "get_sticker_recommendation_text",
                        lambda **kw: _FAKE_STICKER)
    # 表情包时机（B1 P4）会读真实 data/ 下的使用记录，等于把一份**外部状态**
    # 混进基线。这里钉成"这一轮可以发"，只保留 get_sticker_recommendation_text
    # 这一个出口，基线的变化才只反映 prompt 结构本身。
    monkeypatch.setattr(sticker_service, "offer_sticker_for_prompt",
                        lambda **kw: {"offer": True, "tags": [], "turn_index": 1})


def _build_full():
    """覆盖全部 P0/P1/P2 分支的一次构建（除 storage+user_query 那条检索路）"""
    from src.core.prompt_builder import PromptBuilder
    return PromptBuilder.build(
        base_prompt="你是银狼。这是桌面提示词快照使用的固定背景。上一次对话是在周末，聊天伙伴刚刚忙完一周的工作。两个人打算晚饭后一起去散步，路上顺便看看那家重新开张的旧书店。",
        persona_name="银狼",
        is_call_mode=False,
        mood_engine=_FakeMood(),
        relationship=_FakeRelationship(),
        emotion_trend=_FakeEmotionTrend(),
        episodic=_FakeEpisodic(),
        recalled_memory="- 他突然想起了快递那件事",
        mem=_FakeMem(),
        game_context="## 游戏上下文\n他在打三角洲",
        last_message_time=_LAST_MESSAGE_TIME,
        user_query=None,          # 不走检索（要真库，非确定）
        storage=None,
        user_profile=_FakeUserProfile(),
        core_memory_text="## 你对他的认知（你自己维护）\n- 他对芒果过敏",
        life_text="## 你最近的生活\n你在打排位",
        insights_text="## 你的反思\n你觉得自己说话太碎",
        topic_chain=_FakeTopicChain(),
        correction_learner=_FakeCorrectionLearner(),
        rhythm_analyzer=_FakeRhythm(),
        emotion_anchor=_FakeEmotionAnchor(),
        personality_core=_FakePersonalityCore(),
        drive_behavior={"好奇": 0.6},
        inner_thought="他今天话很少",
        conversation_mode="## 对话模式\n深度聊",
    )


def _build_minimal():
    """只给人设、其余全空 —— 桌面端最常见的那次调用"""
    from src.core.prompt_builder import PromptBuilder
    return PromptBuilder.build(base_prompt="你是银狼。", persona_name="银狼")


def _render():
    """两次构建拼成一份快照文本（带分隔头，便于 diff 时看出是哪一段变了）"""
    return (
        "===== FULL =====\n" + _build_full() + "\n"
        "===== MINIMAL =====\n" + _build_minimal() + "\n"
    )


# ══════════════════════════════════════════════════════════
#  门禁
# ══════════════════════════════════════════════════════════

def test_g11_owner_prompt_matches_baseline(monkeypatch):
    """不传 contact_context 时，系统提示必须与改动前的快照逐字节相同

    变异方式（应让本条变红）：让 P1 新加的分层分支无条件生效（`if True`），
    或把 `contact_context=None` 的判定写成 `is not None` 取反。
    """
    _freeze(monkeypatch)
    got = _render()

    if _UPDATE:
        _SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        _SNAPSHOT.write_text(got, encoding="utf-8", newline="\n")
        pytest.skip(f"已重录基线: {_SNAPSHOT}（PURESIS_UPDATE_PROMPT_BASELINE=1）")

    assert _SNAPSHOT.exists(), (
        f"基线快照缺失: {_SNAPSHOT}\n"
        f"首次生成: PURESIS_UPDATE_PROMPT_BASELINE=1 python -m pytest "
        f"tests/test_prompt_owner_baseline.py"
    )
    expected = _SNAPSHOT.read_text(encoding="utf-8")

    if got != expected:
        # 逐行定位第一个差异 —— 整串 diff 在 3000 字里看不出来
        got_lines, exp_lines = got.splitlines(), expected.splitlines()
        first = next((i for i, (a, b) in enumerate(zip(got_lines, exp_lines)) if a != b),
                     min(len(got_lines), len(exp_lines)))
        raise AssertionError(
            "系统提示与基线不一致（桌面端零回归被破坏）\n"
            f"第 {first + 1} 行起出现分歧:\n"
            f"  基线: {exp_lines[first] if first < len(exp_lines) else '<EOF>'!r}\n"
            f"  现在: {got_lines[first] if first < len(got_lines) else '<EOF>'!r}\n"
            f"行数 基线={len(exp_lines)} 现在={len(got_lines)}\n"
            f"若这是**有意**改的系统提示文案，带 PURESIS_UPDATE_PROMPT_BASELINE=1 "
            f"重录并在提交信息里写明理由。"
        )


def test_g11b_baseline_is_deterministic(monkeypatch):
    """连跑两次必须完全相同 —— 否则上面的 `==` 早晚因不确定源自己变红"""
    _freeze(monkeypatch)
    assert _render() == _render()


def test_g11c_baseline_actually_contains_the_sections(monkeypatch):
    """快照非空且真的含有各段 —— 防"基线被录成空串"这种假绿"""
    _freeze(monkeypatch)
    got = _render()
    for marker in (
        "你是银狼。",                  # P0 人设
        "## 你现在的心情",              # P0 心情
        "表情符号纪律",                 # P0 emoji 纪律
        "## 你们的关系",                # P1 关系
        "## 用户的情感状态",            # P1 对方情绪
        "## 关于他",                    # P1 对方画像
        "## 你对他的认知（你自己维护）",  # P1 认知块
        "现在的时间是2026年10月20日 20:00",  # P1 时间上下文（冻结值）
        "2天前",                        # 相对时间分支
        "## 你最近的生活",              # P1 生活（2026-10-23 从 P2 提上来）
        "## 游戏上下文",                # P2 游戏
        "## 表情包使用指南",            # P2 表情包（已替换为固定串）
    ):
        assert marker in got, f"基线里缺了这一段: {marker!r}"


def test_g11d_life_and_memory_survive_p2_budget_cut(monkeypatch, memory_prompt_base):
    """生活段与记忆段必须在 P1：P2 预算吃完时它们仍留在 prompt 里

    2026-10-23 P1 真机验收发现：P2 裁剪是断尾，P0+P1 吃满 MAX_TOKENS 时
    第一个 P2 段（`life_text`）被整段丢掉，生活等于没注入。修法是把
    `life_text` 提到 P1。
    2026-10-24 扩展：全部记忆段（recalled_memory 等）同样从 P2 保送 P1 ——
    银狼底座 3022 tok 下旧预算让记忆一轮都没到场过（详见
    tests/test_prompt_budget_gate.py 的背景说明）。本条顺手锁桌面路径。

    变异方式（应让本条变红）：把 `life_text` / `recalled_memory` 的
    sections.append 改回 ("p2", ...)。
    """
    from src.core.prompt_builder import PromptBuilder

    monkeypatch.setattr(PromptBuilder, "MAX_TOKENS", 200)
    monkeypatch.setattr(PromptBuilder, "P2_ROOM", 0)   # 配饰零空间
    out = PromptBuilder.build(
        base_prompt=memory_prompt_base,
        persona_name="银狼",
        life_text="## 你最近的生活\n[昨晚] 困得厉害，想消失一阵。",
        recalled_memory="- 他提过要转行",
        game_context="## 游戏上下文\n" + "很长的画面描述" * 100,  # P2，超预算
    )

    assert "## 你最近的生活" in out, "生活段被 P2 预算裁掉了 —— 它必须待在 P1"
    assert "他提过要转行" in out, "recalled_memory 被裁掉了 —— 记忆段必须保送 P1（2026-10-24）"
    assert "很长的画面描述" not in out, "超预算的 P2 段没被裁，用例前提失效"
