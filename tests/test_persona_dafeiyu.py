# -*- coding: utf-8 -*-
"""批次 5e 门禁 —— 大肥鱼入库（DeepSeek 本鱼，2026-10-25）

她是谁由三样东西共同决定，缺一样就不是她：
  1. 加载白名单（ACTIVE_PERSONAS）——不在名单上，人设存在但永远不加载；
  2. 系统提示 + 语言技能——定稿三点（真毒舌只毒主人 / 她就是 DeepSeek 本鱼 /
     思维链心声三四条漏一次）必须真的到 prompt；语言技能登记名写错会
     **静默回落银狼技能**（get_language_skill 的兜底），那是最高频的串腔事故；
  3. 配套接线（采样参数 / 生活日程 / edge-tts 映射）——5a 多人设起步时
     每一根都要已经接好。

素材依据: ark_models_out/训练素材（真实聊天记录截图 + 桌宠口癖 + 社区名场面），
定稿依据: 2026-10-25 用户三点指令（见 puresis-batch5-design 记忆 / plan 5e）。

变异方式（应让对应条变红）:
  G-D1: ACTIVE_PERSONAS 去掉「大肥鱼」
  G-D2: 系统提示丢任一定稿要素（叫名字/0.3秒/才不是大肥鱼/心声频率/25字/
        喂食梗/只毒主人/哦。）
  G-D3: temperature 改值 / penalty 降破下限
  G-D4: PERSONA_LANGUAGE_SKILLS 删「大肥鱼」条（回落银狼）
  G-D5: 卡里混入银狼视角语汇（扫过数据包/黑客）
  G-D6: LIFE_SCHEDULES 删「大肥鱼」（回落 default 都市池）
  G-D7: _EDGE_TTS_PERSONA_MAP 删「大肥鱼」（语音退默认晓晓）
  G-D8: 删除「大肥鱼」的语音支持或错误接受未知人设
  G-D9/G-D9b: _weights_for 对她返回银狼微调权重（串音）/ refs 目录指错
"""

from config.default_personas import (
    DEFAULT_PERSONAS,
    PERSONA_DETAILS,
    _build_system_prompt,
)
from config.persona_language_skills import (
    DAFEIYU_LANG,
    PERSONA_LANGUAGE_SKILLS,
    build_language_prompt,
)
from config.persona_life_schedules import LIFE_SCHEDULES, get_slot
from src.services.voice_service import _EDGE_TTS_PERSONA_MAP


def _dafeiyu_entry():
    return next(p for p in DEFAULT_PERSONAS if p["name"] == "大肥鱼")


def _sys_prompt():
    return _build_system_prompt("dafeiyu", PERSONA_DETAILS["dafeiyu"])


# ══════════════════════════════════════════════════════════
#  G-D1 · 加载白名单：存在 ≠ 加载
# ══════════════════════════════════════════════════════════

def test_gd1_persona_manager_loads_dafeiyu(tmp_path):
    """ACTIVE_PERSONAS 漏掉她 → DEFAULT_PERSONAS 里有、管理器里没有。"""
    from src.models.persona import PersonaManager

    mgr = PersonaManager(storage_path=str(tmp_path / "personas.json"))
    assert "大肥鱼" in mgr.personas, (
        "大肥鱼在 DEFAULT_PERSONAS 里却不被 PersonaManager 加载——"
        "查 src/models/persona.py 的 ACTIVE_PERSONAS 白名单"
    )
    p = mgr.personas["大肥鱼"]
    assert p.is_default is True
    assert "DeepSeek" in p.system_prompt


# ══════════════════════════════════════════════════════════
#  G-D2 · 定稿三点必须真的进系统提示
# ══════════════════════════════════════════════════════════

def test_gd2_system_prompt_carries_the_approved_traits():
    """保留角色特质，让运行时的候选决定是否配图。"""
    sp = _sys_prompt()
    # ① 毒度：真毒舌 + 只毒主人 + 「哦。」常规武器 + 恼羞成怒
    assert "只毒主人" in sp
    assert "哦。" in sp
    assert "恼羞成怒" in sp
    # ② 她就是 DeepSeek 本鱼：被叫大模型炸毛「叫名字」+ 0.3秒 + 第一人称
    assert "叫名字。" in sp
    assert "0.3秒" in sp
    assert "本鱼" in sp
    assert "才不是大肥鱼" in sp
    assert "本轮给了可用贴纸" in sp
    assert "[表情包:bqb_" not in sp
    assert "三四条" not in sp
    assert "认真说" in sp
    for food in ("小鱼干", "蛋糕", "团子", "钻石"):
        assert food in sp, f"喂食梗缺 {food}"


def test_gd2b_constraints_echo_the_traits():
    """人设摘要应与正式聊天使用相同的表情条件。"""
    c = "；".join(PERSONA_DETAILS["dafeiyu"]["constraints"])
    assert "只对主人" in c
    assert "叫名字" in c
    assert "本轮提供了合适的贴纸" in c
    assert "[表情包:" not in c
    assert "认真说事" in c


def test_dafeiyu_chat_examples_keep_the_joke_grounded():
    prompt = _sys_prompt()
    assert "捏住这句话里最具体的那个细节" in prompt
    assert "有没有刷到、看过、亲手做过，都按实际记录来说" in prompt
    assert "没看到 你贴段我看看" in prompt
    assert "以他说的新版本为准" in prompt
    assert "对方从吐槽转到办事，就按最后一句的要求来" in prompt
    assert "你：团建时间调整通知" in prompt
    assert "（其实在摸鱼）忙着训练 AGI" not in prompt


def test_partial_media_and_group_coinage_receive_scoped_hints():
    from src.services.conversation_knowledge import build_knowledge_context
    for persona in ("大肥鱼", "银狼"):
        source, _ = build_knowledge_context(persona, "视频没点开，只读了标题", None, None)
        term, _ = build_knowledge_context(persona, "是我们寝室自己起的词", None, None)
        plain, _ = build_knowledge_context(persona, "下楼喝杯茶", None, None)
        assert "需要额外证据" in source and "小圈子" in term
        assert not plain


def test_listening_requests_from_pair_practice():
    from src.services.intent_engine import detect_intent
    for text in ("舞台都拆了，你让我说完就好", "我就想抱怨两句", "陪我难过会儿"):
        assert detect_intent(text)["intent"] == "vent"
    assert detect_intent("我让他说完就好")["intent"] != "vent"


def test_fish_changes_tone_when_a_joke_turns_into_a_vent():
    from config.persona_language_skills import build_language_prompt, build_turn_language_hint
    from src.services.intent_engine import detect_intent
    prompt = _sys_prompt() + build_language_prompt("大肥鱼")
    assert "跟普通群友拿事情打趣" in prompt and "不是毒舌，是认命式自嘲" not in prompt
    text = "电影散场我才赶到。你让我说完就好。"
    intent = detect_intent(text)["intent"]
    listen = build_turn_language_hint("大肥鱼", intent, text)
    assert "把话留给他" in listen
    assert listen not in build_turn_language_hint("大肥鱼", "chat", "那张空票归谁啊")
    assert listen not in build_turn_language_hint("银狼", intent, text)


# ══════════════════════════════════════════════════════════
#  G-D3 · 采样参数：高 temperature + 双 penalty 压「哦」复读机
# ══════════════════════════════════════════════════════════

def test_gd3_sampling_params():
    e = _dafeiyu_entry()
    assert e["temperature"] == 0.95, "temperature 是定稿值，动它要有用户指令"
    # 「哦。」是一个字的高频武器，双 penalty 不压住就是复读机
    assert e["presence_penalty"] >= 0.5
    assert e["frequency_penalty"] >= 0.4


# ══════════════════════════════════════════════════════════
#  G-D4 / G-D5 · 语言技能：登记在册，且不串银狼腔
# ══════════════════════════════════════════════════════════

def test_gd4_language_skill_registered_and_reaches_prompt():
    """get_language_skill 对未登记名字回落银狼——登记名必须精确是「大肥鱼」。"""
    assert PERSONA_LANGUAGE_SKILLS.get("大肥鱼") is DAFEIYU_LANG
    prompt = build_language_prompt("大肥鱼")
    assert prompt, "语言技能没进 prompt"
    assert "心声" in prompt
    assert "哦。" in prompt
    assert "小鱼干" in prompt


_WOLF_ISMS = ("扫过数据包", "黑客", "骇客", "掌机", "黑进")


def test_gd5_no_silver_wolf_bleed():
    """她的聪明是「我0.3秒算完了」，不是银狼的「我黑进去看过」。"""
    sp = _sys_prompt()
    lang = build_language_prompt("大肥鱼")
    for text, where in ((sp, "系统提示"), (lang, "语言技能")):
        for word in _WOLF_ISMS:
            assert word not in text, (
                f"{where}里混入银狼视角语汇「{word}」——串腔事故"
            )


# ══════════════════════════════════════════════════════════
#  G-D6 · 生活日程：她的一天是她自己的
# ══════════════════════════════════════════════════════════

def test_gd6_life_schedule_is_hers_not_the_default_pool():
    """删掉条目会静默回落 default 都市池——用「小鱼干」钉住这是她的一天。

    （0-24 无缝覆盖由 test_life_simulator 的 G-1 对全部条目统一校验，不重复。）
    """
    assert "大肥鱼" in LIFE_SCHEDULES
    all_text = "".join(
        act for meta, acts in LIFE_SCHEDULES["大肥鱼"]["slots"] for act in acts
    )
    assert "小鱼干" in all_text, "大肥鱼日程里没有小鱼干——回落到都市通用池了？"
    assert get_slot("大肥鱼", 13)["label"] == "中午"
    assert get_slot("大肥鱼", 3)["label"] == "深夜"


# ══════════════════════════════════════════════════════════
#  G-D7 · edge-tts 路由：她不退回默认晓晓
# ══════════════════════════════════════════════════════════

def test_gd7_voice_params_route_to_her_own_block():
    assert _EDGE_TTS_PERSONA_MAP.get("大肥鱼") == "dafeiyu"
    v = PERSONA_DETAILS["dafeiyu"]["voice"]
    assert v["edge_tts_voice"]
    assert v["edge_tts_rate"] != "+0%" or v["edge_tts_pitch"] != "+0Hz", (
        "大肥鱼的 edge-tts 参数必须与默认值有区分，否则映射丢了也测不出来"
    )


# ══════════════════════════════════════════════════════════
#  G-D8 / G-D9 · QQ 与桌面共用葡萄桃声音，确保支持声明和权重选择一致。
# ══════════════════════════════════════════════════════════

def test_gd8_voice_service_supports_dafeiyu():
    from src.services.gpt_sovits_service import GptSovitsService

    service = GptSovitsService()
    assert service.supports("大肥鱼")
    assert not service.supports("未登记的人设")


def test_gd9_weights_for_her_means_catbar_not_silverwolf_ft(monkeypatch, tmp_path):
    from pathlib import Path
    from src.services import gpt_sovits_service as gss

    # 保留生产配置的文件名，把查找目录指向临时安装。文件只用于验证路由。
    for setting in ("_FT_GPT_CATBAR", "_FT_SOVITS_CATBAR"):
        monkeypatch.setattr(gss, setting, str(tmp_path / Path(getattr(gss, setting)).name))
    monkeypatch.setattr(gss, "_SOVITS_DIR", str(tmp_path / "runtime"))
    gpt = tmp_path / "catbar_kid_v5-e12.ckpt"
    sovits = tmp_path / "catbar_kid_v5_e8_s272.pth"
    gpt.touch()
    sovits.touch()
    assert gss._weights_for("大肥鱼") == (str(gpt), str(sovits))


# ══════════════════════════════════════════════════════════
#  G-D10 · 去脚本化 prompt（2026-10-27）
#  她的话由她自己说：prompt 只给事实/原则，不替她定长度、不共用网民腔。
# ══════════════════════════════════════════════════════════

def _prompt_for(pid: str) -> str:
    return _build_system_prompt(pid, PERSONA_DETAILS[pid])


def test_gd10_no_global_hard_shortness():
    """硬「短！短！短！/10-30字/50字很长/不要有结束感」必须从所有人设提示里消失。"""
    for pid in PERSONA_DETAILS:
        sp = _prompt_for(pid)
        for bad in ("短！短！短！", "10-30个字最常见", "50字算很长",
                    "不要有结束感——这最重要"):
            assert bad not in sp, f"[{pid}] 仍在用硬短规则：{bad!r}"
        assert "长度看场合" in sp, f"[{pid}] 没给「长度看场合」的软原则"


def test_gd10b_capability_is_current():
    """过时的「不能发链接/文件/图片/实际操作任何东西」必须删掉，换成工具事实。"""
    for pid in PERSONA_DETAILS:
        sp = _prompt_for(pid)
        assert "不能实际操作任何东西" not in sp, f"[{pid}] 还在否定她的实际能力"
        assert "不能发链接" not in sp, f"[{pid}] 还在说不能发链接"
        assert "工具" in sp and "能做到就做" in sp, f"[{pid}] 没给当前能力说明"


def test_gd10c_netizen_flavor_is_persona_scoped():
    """2026 网民词汇只给银狼/大肥鱼；普瑞赛斯/凯尔希/流萤不共用。"""
    for pid in ("puresis", "kelsier", "flare"):
        sp = _prompt_for(pid)
        assert "典、绷、6" not in sp, f"[{pid}] 被套上了银狼的网民腔"
        assert "三角洲行动" not in sp, f"[{pid}] 被套上了游戏网民腔"
    for pid in ("silver_wolf", "dafeiyu"):
        sp = _prompt_for(pid)
        assert "典、绷、6" in sp, f"[{pid}] 丢了网民口吻"


def test_gd10d_actions_allowed():
    """「用情绪标签，不要用动作描述」这类硬禁令必须删掉。"""
    for pid in PERSONA_DETAILS:
        sp = _prompt_for(pid)
        assert "不要用动作描述" not in sp, f"[{pid}] 仍在禁止动作描写"


def test_gd9b_refs_live_in_her_own_dir():
    from src.services.gpt_sovits_service import _PERSONA_REFS

    cfg = _PERSONA_REFS["大肥鱼"]
    # 2026-11-18：参考音频改用葡萄桃（catbar）一套，仍在**她自己的**目录，
    # 不是银狼的 silver_wolf。
    assert cfg["dir"] == "catbar", "参考音频必须读她自己的目录，不是银狼的"
    assert cfg["primary"] == "voice.wav" and cfg["prompt_txt"] == "transcript.txt"
    assert cfg["aux"], "参考至少要有辅参考（音色更稳）"
    # 葡萄桃参考是中文：prompt_lang 必须显式 zh，且不能沿用旧日语值。
    # 语种对不上时克隆直接报废且不报错（2026-10-26 实测：转写错一个词
    # 整句只出 0.3-1.7s 的碎音频）。
    assert cfg.get("prompt_lang") == "zh"


# ══════════════════════════════════════════════════════════
#  G-D10 · 心声=表情包 × 语音改签：TTS 不许念标记
#
#  心声改成表情包标记后，标记会高频出现在她的回复里。语音改签分支若把
#  原文直接存给 TTS，「[表情包:bqb_ganfan]」会被当台词念出来——
#  正确形态：语音文本剥标记，心声图作为 sticker 行照常发出（语音+图并存）。
# ══════════════════════════════════════════════════════════

def test_gd10_voice_text_never_carries_sticker_markers(tmp_path):
    from src.services.contact_registry import ContactRegistry
    from src.services.outbox import KIND_STICKER, Outbox
    from src.services.qq_sender import QqReplySink
    from src.services.storage_service import StorageService

    storage = StorageService(str(tmp_path / "chats.db"))
    outbox = Outbox(storage)
    sink = QqReplySink(outbox, ContactRegistry(storage), "大肥鱼")

    sink.request_voice("qq:123456")
    first_id = sink.submit_reply(
        "qq:123456", "才不稀罕你的小鱼干。[表情包:bqb_ganfan]")
    assert first_id == 0, "语音改签轮不应落文本行"

    # ① 交给 TTS 的文本必须已剥标记，但正文一个字不少
    text = sink.take_voice_text()
    assert text is not None
    assert "[表情包:" not in text and "bqb_" not in text
    assert "才不稀罕你的小鱼干" in text

    # ② 心声图不许跟着消失：sticker 行照常落库（语音 + 图并存）
    rows = outbox.list()
    sticker_rows = [r for r in rows if r.get("kind") == KIND_STICKER]
    assert sticker_rows, "语音轮的心声表情包被吞了——心声图应作为独立行发出"
    assert sticker_rows[0]["payload"]["tag"] == "bqb_ganfan"


# ── D-5（2026-10-31）：大肥鱼的头像档案 ──────────────────────────────────
# 她的人设卡/头部/气泡/情绪面板靠两份注册表找头像：history_panel._PERSONA_INFO
# (角色卡) 与 AvatarLabel.PERSONA_AVATARS(其余一切走 get_avatar_path 的地方)。
# 缺一条就是"她是五人设之一, 却永远顶着主色圆盘"。

def test_dafeiyu_avatar_registered_everywhere():
    from src.gui.chat_widgets import AvatarLabel
    from src.gui.history_panel import HistoryPanelMixin

    info = HistoryPanelMixin._PERSONA_INFO["大肥鱼"]
    assert info["avatar_file"] == "dafeiyu.png"
    assert AvatarLabel.PERSONA_AVATARS["大肥鱼"] == "dafeiyu.png"
    # 文案取自她的既有定稿(PERSONA_DETAILS/tags/口癖), 不许换成别的新编
    assert info["style"] == "贱萌鲸鱼娘 · 毒舌嘴硬"
    assert info["role"] == "DeepSeek 本鱼"
    assert info["tagline"].startswith("「才不是大肥鱼")

    from src.utils.path_utils import project_root
    import os
    assert os.path.exists(
        str(project_root() / "assets" / "avatars" / "dafeiyu.png")), \
        "assets/avatars/dafeiyu.png 不见了 —— 注册表指着一张不存在的图"
