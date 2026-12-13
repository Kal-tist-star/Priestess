# -*- coding: utf-8 -*-
"""桌宠情绪指令 —— 封闭词表 `[情绪:xxx]` 的解析与接线

**为什么长这样**(三条都是实测推翻了初判之后才定下的):

① 桌宠表情今天 **100% 由 `desktop_overlay._random_emotion` 每 8 秒一拍**驱动 ——
   模型侧的信号一直是空的:`prompt_builder` 文字模式那句原文是「不要使用任何语音
   情绪标签」, 而 `is_call_mode=False` 在 `chat_manager` 里**写死** ⇒ 通话模式那句
   永不出现, 模型从不输出任何可被识别的情绪标记。(`main_window._update_pet_emotion`
   那条 16 键中文子串扫描其实**早就挂在每次回复上**了 —— 堵点全在信号源。)

② 不复用 `[sticker:xxx]`: 它排在 p2 段的**最后**, 而超预算裁剪是 `break`
   ⇒ 长对话里第一个被裁, 情绪会静默消失。

③ 在**写入前**剥离, 而不是像 sticker 那样在显示时剥离: `data/chats.db` 会被其他
   实例读。剥离在 `get_ai_response` 那侧 ⇒ DB/历史/
   导出/记忆**全程干净**。

④ 形态选 `[情绪:x]` 而不是沿用 `(x)`: `strip_actions` 的括号正则会把
   `(思考)`/`(爱)`/`(喜欢)` **整段吃掉**(16 键 × 2 种括号实测 6 组消失) ——
   沿用括号 = 8 个情绪里 `thinking`/`love` 先天不可达。
"""
import ast
import pytest
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.utils.text_cleaner import (      # noqa: E402
    PET_EMOTION_WORDS, clean_for_storage, extract_pet_emotion, strip_actions,
)

def _read_ast(rel):
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, rel), encoding="utf-8-sig") as fh:
        src = fh.read()
    return src, ast.parse(src)


_TMPL = "今天真不错呢。[情绪:%s]"


def _extract(words, tmpl=_TMPL, table=None):
    """把每个词按 `tmpl` 的样子送进真链(`strip_actions` → `extract_pet_emotion`),
    返回 {词: (抽出的情绪键 or None, 抽完的正文)}。

    刻意走 `strip_actions` 而不是直接调 `extract_pet_emotion`: 要测的正是
    "经过真实的前置清理之后还活着吗" —— ④ 那个坑就发生在这一层。
    `tmpl`/`table` 是给**区分度自检**用的把手(换成圆括号形态 / 换一份假期望),
    正常调用一律走默认值。
    """
    out = {}
    for w in words:
        body, key = extract_pet_emotion(strip_actions(tmpl % w))
        out[w] = (key, body)
    return out


def _bad(words, tmpl=_TMPL, table=None):
    """判据本体: 返回"没能被正确抽出"的词 —— 供各用例与**区分度自检**共用。

    期望取自 `table`(默认真词表)。⚠️ 期望必须**可由调用方替换**: 否则判据只是在
    复述词表 —— "抽不出来"和"本来就不该抽出来"长得一模一样, 判据永远绿。
    """
    table = PET_EMOTION_WORDS if table is None else table
    bad = []
    for w, (key, body) in _extract(words, tmpl, table).items():
        if key != table.get(w) or "[情绪:" in body \
                or "今天真不错呢" not in body:
            bad.append("%s → key=%r body=%r" % (w, key, body))
    return bad


# ══════════════════════════════════════════════════════════
#  E1 词汇表 ↦ 桌宠素材: 一个词都不许落空
# ══════════════════════════════════════════════════════════
def test_every_word_maps_to_a_real_pet_face():
    """E1: `PET_EMOTION_WORDS` 的 8 个值**全部**是 DesktopOverlay 真有的表情档

    关类不关档: 任何一侧加词/改键立刻红。反向(EMOTIONS 加了第 10 档而词表没跟上)
    **不**判红 —— 那只是"多一张没人能触发的图", 是素材缺口不是缺陷(如实登记在
    desktop_overlay 的缺口表里)。
    """
    from src.gui.desktop_overlay import DesktopOverlay

    missing = sorted(set(PET_EMOTION_WORDS.values()) - set(DesktopOverlay.EMOTIONS))
    assert not missing, (
        f"这些情绪键在 DesktopOverlay.EMOTIONS 里没有对应素材: {missing} —— "
        f"模型写了它, 桌宠只会静默回落待机")
    assert len(PET_EMOTION_WORDS) == 8, (
        f"词表有 {len(PET_EMOTION_WORDS)} 个词 —— 数量变了请连带看: 提示词里那份"
        f"是**生成**的(E4), 素材缺口表(desktop_overlay), 以及本文的用例数目")
    assert "idle" not in PET_EMOTION_WORDS.values(), (
        "idle 是**闲置档**不是表情(desktop_overlay.ANIM_FOR_EMOTION 里它是特例) —— "
        "模型不该被允许把桌宠拨回待机")


# ══════════════════════════════════════════════════════════
#  E2 真链往返: 8 个词逐个过 strip_actions 之后仍然抽得出来
# ══════════════════════════════════════════════════════════
def test_all_words_survive_the_real_cleanup_chain():
    """E2: 8 个词**逐个**穿过 `strip_actions` → `extract_pet_emotion` 仍能抽出

    这条直接杀掉 ④ 那一类静默失效: 若哪天把标记改回括号形态, `(思考)`/`(爱)`/
    `(喜欢)` 会被 `strip_actions` 整段吃掉, 于是 key 变 None ⇒ 这里红。
    """
    bad = _bad(list(PET_EMOTION_WORDS))
    assert not bad, (
        f"这些词穿过清理链之后没能抽出情绪(或被吃掉了正文): {bad} —— "
        f"注意 `[情绪:…]` 的方括号是**刻意**的: 圆括号会被 strip_actions 吃掉")
    got = _extract(list(PET_EMOTION_WORDS))
    assert sorted(k for k, _ in got.values()) == sorted(PET_EMOTION_WORDS.values()), \
        "抽出的键集与词表的值集不等 —— 有词被映射到了别的档"

    # ── 区分度自检(两条, 都用同一套判据) ──
    # ① 换成**圆括号**形态 —— 判据必须报警。这正是 ④ 那个坑: (思考)/(爱)/(喜欢)
    #    会被 strip_actions 整段吃掉(key 变 None)。实测 `strip_actions("…(思考)")`
    #    返回不含标记的正文。这条证明"判据抓得住标记被吃"这一类失效。
    assert _bad(["思考"], tmpl="今天真不错呢。(%s)"), (
        "自检失败: 判据对**圆括号**形态没报警 ⇒ 它测不出 strip_actions 吃标记那一类, "
        "而 E2 存在的全部理由就是防那一类")
    # ② 给一份**词表里没有的期望**(模拟"表说有、链里却丢了"): 抽不出来时必须报警。
    #    没有这条的话, 默认期望 = 词表 ⇒ "未知词返回 None"与"已知词被吃掉"同形,
    #    判据只会复述词表。
    assert _bad(["胡说八道"], table={"胡说八道": "happy"}), (
        "自检失败: 明明抽不出东西, 判据却放行 ⇒ 它没有区分度, E2 的全绿不算数")


# ══════════════════════════════════════════════════════════
#  E3 剥离的边界: 未知名/半角冒号/多次出现/无标记
# ══════════════════════════════════════════════════════════
def test_the_marker_is_always_stripped_even_when_unknown():
    """E3: 标记必须**无条件**从正文里消失 —— 认识的抽走, 不认识的也照样抹掉

    "认识的抽走、不认识的留着"是最容易写出来的形态, 也最糟: 指令是给机器看的,
    漏进气泡就是穿帮(而它又长得像正文, 肉眼扫过去不一定看得见)。
    """
    # 半角冒号 + 词在中间 + 未知词
    body, key = extract_pet_emotion("开头[情绪:开心]结尾")
    assert body == "开头结尾" and key == "happy", (body, key)
    body, key = extract_pet_emotion("开头[情绪:不知道什么鬼]结尾")
    assert body == "开头结尾", f"未知名没被剥离, 正文里留着: {body!r}"
    assert key is None, f"未知名不该给出情绪键: {key!r}"

    # 全角冒号 / 词表之外的**已知**情绪(不在封闭表里) 也是 None
    assert extract_pet_emotion("x[情绪：得意]y") == ("xy", "smug")
    assert extract_pet_emotion("x[情绪：暴躁]y") == ("xy", None)

    # 多次出现: 全抹掉, 取**第一个认得的**
    assert extract_pet_emotion("[情绪:开心]a[情绪:伤心]") == ("a", "happy")
    assert extract_pet_emotion("[情绪:瞎写的]a[情绪:伤心]") == ("a", "sad"), \
        "第一个标记不认得时, 后面那个认得的不该被连坐 —— 认不得的跳过, 但照样剥离"

    # 剥离之后两侧的空格收一下(模型爱写成 "你好 [情绪:开心] 呀")
    assert extract_pet_emotion("你好 [情绪:开心] 呀") == ("你好 呀", "happy")

    # 无标记原样返回(空串/None 不炸)
    assert extract_pet_emotion("就是普通一句话") == ("就是普通一句话", None)
    assert extract_pet_emotion("") == ("", None)

    # 不跨行(模型偶尔漏个右括号, 别把后面整段吃掉)
    body, _ = extract_pet_emotion("第一行[情绪:开心\n第二行")
    assert "第二行" in body, f"正则跨行吞了后面的正文: {body!r}"

    # 括号/星号动作照旧由 strip_actions 负责, 两者互不干扰
    # (用"拿起手机"而不是"叹气": 后者在 _EMOTION_KEYWORDS 里, strip_actions 会
    #  **保留**它 —— 那是它的职责, 别拿它当"该被删掉的动作")
    body, key = extract_pet_emotion(strip_actions("（拿起手机）[情绪:伤心]我没事"))
    assert body == "我没事" and key == "sad", (body, key)

    # ── 下面四条是质量审查实测出来的**漏网**修完之后补的(D2) ──
    assert extract_pet_emotion("开头[情绪:]结尾") == ("开头结尾", None), \
        "空词 `[情绪:]` 原先漏网(词长下界是 1)"
    assert extract_pet_emotion("开头[情绪:]开心") == ("开头开心", None), \
        "空词后面的正文被连坐吃掉了"
    assert extract_pet_emotion("【情绪:开心】正文") == ("正文", "happy"), \
        "全角方括号【】原先**原样漏进正文**"
    assert extract_pet_emotion("正文［情绪：伤心］") == ("正文", "sad"), \
        "全角方括号［］原先**原样漏进正文**"

    # 负控: 系统的方括号标记一个字节都不许动 —— 全角那对方括号是本次扩面的
    # 风险点(字符类放宽之后最容易顺手吃错), 所以在这里钉死。
    for sysmsg in ("[系统: 今天下雨]", "[AI回复为空]", "看这张[图片]",
                   "[搜索: 天气]", "[sticker:happy]", "[注: 见上]"):
        assert extract_pet_emotion(sysmsg) == (sysmsg, None), \
            f"误吃了系统的方括号标记: {sysmsg!r}"


# ══════════════════════════════════════════════════════════
#  E4 提示词里的那份**是生成**的, 不是手抄的
# ══════════════════════════════════════════════════════════
def test_prompt_lists_the_same_closed_vocabulary():
    """E4: 真跑 `PromptBuilder.build` —— 8 个词一个不少地出现在**文字模式**提示里

    判据断的是**产出的提示串**(行为), 不是源码里有没有那行字: 提示词与解析器
    漂移的代价是"模型写了一个解析器不认的词" ⇒ 静默回落待机, 而两边各自看着都对。

    另断一条**模式边界**: 通话模式那句「请使用语音情绪标签」的词表与这套**完全
    不同**(四个角色还各不同), 两套混起来会让桌宠情绪在通话档被 (温柔) 之类触发 ——
    所以这套只许出现在文字模式。
    """
    from src.core.prompt_builder import PromptBuilder

    text_mode = PromptBuilder.build("你是银狼。", "银狼", is_call_mode=False)
    # 断**整串生成物**, 不是逐词 "in": 逐词判会被提示里别处恰好出现的同一个汉字
    # 骗过去(实测: 从表里去掉"爱"之后逐词判**仍然全绿** —— 别处有个"爱")。
    vocab = "、".join(PET_EMOTION_WORDS)
    assert vocab in text_mode, (
        f"文字模式的系统提示里没有这份**完整**词表({vocab!r})—— 提示词那份必须"
        f"**生成**自 PET_EMOTION_WORDS(text_cleaner), 手抄一份必然漂移")
    # **双向**: 只断"8 个词都在"的话, 往里手加第 9 个词本用例照样绿 —— 而那正是
    # E4 存在的理由(模型写了一个解析器不认的词 ⇒ 桌宠静默回落待机, 而两边各自
    # 看着都对)。所以把词表**整段**从提示里切出来做逐项相等: 以那份完整词表为
    # 锚, 左右各扩到不再是汉字/顿号为止 —— 于是不绑定"只有这八个:"那句话怎么
    # 说(改措辞不会假红), 但多一个词少一个词必红。
    seg = re.search(r"[一-龥、]*" + re.escape(vocab) + r"[一-龥、]*", text_mode)
    assert seg, "提示词里连那份完整词表都找不到 —— 上面那条应该先红"
    listed = [w for w in seg.group(0).split("、") if w]
    assert listed == list(PET_EMOTION_WORDS), (
        f"提示词那份词表与真源**不等**(计划要的是双向比对): 提示词={listed} / "
        f"PET_EMOTION_WORDS={list(PET_EMOTION_WORDS)} —— 多一个词, 模型就会写"
        f"一个解析器不认的标记; 少一个词, 那个情绪就白列")
    assert "[情绪:" in text_mode, (
        "提示词没给出**标记形态** —— 只列词表的话模型不会知道要写成 [情绪:开心]")

    call_mode = PromptBuilder.build("你是银狼。", "银狼", is_call_mode=True)
    # 断的是**这套指令**(标记 + 生成出来的那份词表), 不是"这些汉字不许出现":
    # 通话档的例子表里本来就有 (生气), 而"生气"正好也是本表的一个词 —— 按汉字
    # 判会假红, 按"指令没漏过去"判才是真的。
    assert "[情绪:" not in call_mode, (
        "标记形态漏进了**通话模式** —— 通话档走的是语音情绪标签那一套"
        "(四个角色还各不同), 两套并存会让桌宠被 (温柔) 之类别的东西触发")
    assert "、".join(PET_EMOTION_WORDS) not in call_mode, \
        "文字模式那份**封闭词表**被整段抄进了通话模式"


# ══════════════════════════════════════════════════════════
#  E5 接线: 写入前剥离 + 情绪进 metadata
# ══════════════════════════════════════════════════════════
def test_write_path_strips_before_storage_and_keeps_the_emotion():
    """E5: `chat_manager.get_ai_response` 里, 情绪在**入库之前**就被抽走并留在 metadata

    ⚠️ 已知盲区(如实写明): 这是**接线**判据(调了没 + 结果进没进 metadata), 不是
    完整数据流 —— "抽出来又丢掉、正文仍用旧的"那种写法它抓不到。要真验那一步得把
    `get_ai_response` 的十几个服务全 stub 起来, 代价与收益不成比例; 真正的兜底是
    `text_cleaner` 那侧的行为用例(E2/E3) + 真跑一次看 DB。
    """
    import ast
    src, tree = _read_ast("src/core/chat_manager.py")
    assert src  # 读到了

    fns = [n for n in ast.walk(tree)
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
           and n.name == "get_ai_response"]
    assert len(fns) == 1, f"get_ai_response 找到 {len(fns)} 个(期望 1)"

    called = set()
    meta_keys = set()
    for node in ast.walk(fns[0]):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        called.add(getattr(f, "id", None) or getattr(f, "attr", None))
    for node in ast.walk(fns[0]):
        if isinstance(node, ast.keyword) and node.arg == "metadata" \
                and isinstance(node.value, ast.Dict):
            meta_keys |= {k.value for k in node.value.keys
                          if isinstance(k, ast.Constant)}

    assert "clean_for_storage" in called, (
        "get_ai_response 里没有调 clean_for_storage —— 那是**入库正文的唯一出口**, "
        "绕过它意味着情绪标记会**原样进 DB**(理由见本文件头 ③: DB 会被其他实例读)")
    assert "pet_emotion" in meta_keys, (
        f"助手消息的 metadata 里没有 pet_emotion 键(现有键: {sorted(meta_keys)}) —— "
        f"抽出来的情绪没有落点, 桌宠拿不到")


# ══════════════════════════════════════════════════════════
#  E6 消费端: _update_pet_emotion 读 metadata, 不再扫正文
# ══════════════════════════════════════════════════════════
def test_pet_emotion_comes_from_metadata_not_from_scanning_the_text():
    """E6: `main_window._update_pet_emotion` 只认 metadata["pet_emotion"]

    旧形态是 16 键中文子串扫描(`if f"({tag})" in text`)—— 新机制下它**永不命中**
    (标记在入库前就被剥走了, 且形态是方括号)。留着它不是"多一层保险", 是留一条
    **假的**通路: 它会把 **AI 回复里**任何一处括号词当成情绪去拨桌宠(用户文本
    从来进不去 —— 它读的是 `response.content`, 就是 AI 那段回复)。

    顺带: 旧扫描还有个坑 —— 它按 mapping 的**插入序**取第一个命中, 而
    `DesktopPet.react_to_text` 取的是 `matches[-1]`。两处对"一句话里有俩情绪"的
    裁定相反, 而各自读着都合理。
    """
    src, tree = _read_ast("src/gui/main_window.py")
    fns = [n for n in ast.walk(tree)
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
           and n.name == "_update_pet_emotion"]
    assert len(fns) == 1, f"_update_pet_emotion 找到 {len(fns)} 个(期望 1)"

    src_of_fn = ast.get_source_segment(src, fns[0])
    assert "pet_emotion" in src_of_fn, \
        "_update_pet_emotion 里没有读 metadata['pet_emotion']"
    for tag in ("开心", "得意", "伤心"):
        assert tag not in src_of_fn, (
            f"_update_pet_emotion 里还留着中文子串扫描({tag!r})—— 新机制下它永不"
            f"命中, 只会把**用户自己打的**括号词当成 AI 的情绪")

    # 文字、图片与流式共用一个正式结果展示出口，metadata 只有一个写入点。
    flow_src, flow_tree = _read_ast("src/gui/message_flow.py")
    calls = [(flow_src, n) for n in ast.walk(flow_tree) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", None) == "_update_pet_emotion"]
    assert len(calls) == 1, "正式结果的桌宠情绪应只有一个展示出口"
    bad = []
    for own_src, c in calls:
        seg = ast.get_source_segment(own_src, c.args[0]) if c.args else None
        if len(c.args) != 1 or not (seg or "").endswith(".metadata"):
            bad.append(f"{own_src[c.lineno - 1].strip()[:72]}")
    assert not bad, (
        f"这些调用处传的不是 metadata(情绪在**入库前**就被剥离了, 正文里根本没有; "
        f"传正文 = 桌宠再也收不到信号): {bad}")


# ══════════════════════════════════════════════════════════
#  E7 入库正文的唯一出口: 兜底那条路也不许漏标记
# ══════════════════════════════════════════════════════════
def test_the_empty_reply_fallback_still_strips_the_marker():
    """E7: `clean_for_storage` 的**兜底分支**也必须剥标记

    质量审查实测出来的**本批自己引入的**缺陷: 兜底原写 `text.strip()` —— 那是
    **未清洗的原文**。于是"整条回复只剩动作描写 + 一个情绪标记"这种输入会让
    `[情绪:开心]` 直接落进 `messages.content`, 而 `metadata["pet_emotion"]` 同一
    时刻已经是 `happy` ⇒ 元数据说对了、正文里却躺着一条机器指令 —— 它会出现在
    气泡、**其他实例同步**、导出里。

    这条是**行为级**的(直接喂真函数), 不是源码扫描 —— D1 那个洞正是"扫描看得见
    调用、看不见兜底分支写回了什么"。
    """
    # D1 的原样复现: 清洗完只剩空 + 一个标记
    body, emotion = clean_for_storage("（拿起手机）（打开门）[情绪:开心]")
    assert "[情绪:" not in body, f"兜底把标记写回了正文: {body!r}"
    assert emotion == "happy", f"情绪键丢了(metadata 会与正文对不上): {emotion!r}"
    assert "拿起手机" in body, (
        f"动作描写必须保留(2026-10-27 去脚本化) —— 这条被改掉了: {body!r}")

    # 同一个洞的窄形态: 兜底那一步单独看也不许漏
    assert "[情绪:" not in clean_for_storage("（拿起手机）[情绪:开心]")[0]

    # 真·什么都没有 ⇒ 占位符(空输入不许炸)
    assert clean_for_storage("")[0] == "[AI回复为空]"
    assert clean_for_storage("   ")[0] == "[AI回复为空]"

    # 正常路径也保留动作描写（长度/语气归她，清洗层不删身体语言）
    assert clean_for_storage("你好呀（挥手）[情绪:害羞]") == ("你好呀（挥手）", "shy")


def test_actions_survive_storage():
    """2026-10-27 去脚本化：clean_for_storage 不再调 strip_actions。

    变异：把 clean_for_storage 改回 strip_actions → 本用例红。
    """
    body, emotion = clean_for_storage("（拿起手机）[情绪:开心]")
    assert body == "（拿起手机）" and emotion == "happy"
    body, _ = clean_for_storage("你好呀（挥手）")
    assert "（挥手）" in body, f"动作被洗掉了: {body!r}"


# ══════════════════════════════════════════════════════════
#  E8 记忆层也送清洗后的正文(标记会被回注下一轮)
# ══════════════════════════════════════════════════════════
def test_memory_writes_get_the_cleaned_text_too():
    """E8: 记忆那几处也送 `clean_text` —— 记忆会被**回注**下一轮的 p2 段

    D3(质量审查): 剥离只作用于 `clean_text`, 而 `save_memory(ai_msg=)` /
    `episodic.try_encode` / `mem.record_exchange` / `_calculate_significance`
    原先都送 `response_text`(原文) ⇒ 标记进了情景记忆, 下一轮由 `prompt_builder`
    读 `r['ai_msg']` 回注给模型 —— 那正是本机制要防的"把机器指令喂回模型"。
    用户可见面只有"记忆回注"这一条(记忆面板只渲染 user 那侧), 但口径得一致:
    **记忆记的是说出口的话**, 与入库那条同一个来源。

    2026-10-22 批 6: 这四个调用随回复后副作用扇出搬进了
    `src/core/chat_parts/post_reply_fanout.py::_run_post_reply_fanout` —— 扫描面
    相应扩成"`get_ai_response` + 扇出方法"两个子树。判据本身一字未动:
    仍然要求四个调用一个不少、四个都不许送 `response_text`。
    """
    src, tree = _read_ast("src/core/chat_manager.py")
    fns = [n for n in ast.walk(tree)
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
           and n.name == "get_ai_response"]
    assert len(fns) == 1, f"get_ai_response 找到 {len(fns)} 个(期望 1)"

    fan_src, fan_tree = _read_ast("src/core/chat_parts/post_reply_fanout.py")
    fan_fns = [n for n in ast.walk(fan_tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == "_run_post_reply_fanout"]
    assert len(fan_fns) == 1, f"_run_post_reply_fanout 找到 {len(fan_fns)} 个(期望 1)"

    # 2A：生产写入已集中到 WriteGate，继续检查四条路径，兼查实际传入的字段。
    targets = {"admit_memory", "try_encode", "record_exchange", "_calculate_significance"}
    seen, bad = set(), []
    for fn_node in [fns[0], fan_fns[0]]:
        for node in ast.walk(fn_node):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            assert name != "save_memory", "禁止从回复后处理绕过统一记忆入口"
            if name == "admit_memory":
                payload = node.args[0]
                assert isinstance(payload, ast.Call)
                assert any(kw.arg == "ai_msg" and isinstance(kw.value, ast.Name)
                           and kw.value.id == "clean_text" for kw in payload.keywords), (
                    "准入时 ai_msg 必须显式使用已清洗的 clean_text")
            if name not in targets:
                continue
            seen.add(name)
            for a in ast.walk(node):
                if isinstance(a, ast.Name) and a.id == "response_text":
                    bad.append(f"{name}(...) 送的是 response_text")

    assert seen == targets, (
        f"这些调用没找齐({sorted(targets - seen)}) —— 改名/搬家了本门禁会**静默空跑**, "
        f"请同步(或把新名字加进 targets)")
    assert not bad, (
        f"这些记忆写入送的是**未清洗的原文**(标记会随记忆回注下一轮): {bad}")


def _assigned_names(target):
    """把一个赋值目标里的变量名摊平(管 `a, b = ...` 这种元组)"""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for elt in target.elts for n in _assigned_names(elt)]
    return []


def test_the_streaming_path_also_cleans_before_storage(tmp_path, monkeypatch):
    """流式入口的正式正文、数据库、记忆后处理都不含机器情绪标记。"""
    import asyncio
    from unittest.mock import MagicMock
    from test_reply_scope import make_manager
    cm = make_manager(tmp_path, monkeypatch)
    fanout = MagicMock()
    monkeypatch.setattr(cm, "_run_post_reply_fanout", fanout)
    async def stream(**kwargs):
        yield "你好。"
        yield "[情绪:"
        yield "开心]"
    cm.api_client.chat_stream = stream
    async def run():
        return [part async for part in cm.get_ai_response_stream()]
    assert "".join(asyncio.run(run())) == "你好。"
    message = cm.storage.load_session("a").messages[-1]
    assert message.content == "你好。"
    assert message.metadata["pet_emotion"] == "happy"
    fanout.assert_called_once()
    assert fanout.call_args.kwargs["clean_text"] == "你好。"


@pytest.mark.parametrize("entry", ["text", "image", "stream"])
def test_all_reply_views_forward_metadata(tmp_path, monkeypatch, entry):
    import asyncio
    from src.core.reply_generation import ReplyEvent
    from src.models.chat_message import ChatMessage
    from test_reply_requests import window
    win = window(tmp_path, monkeypatch, stream=entry == "stream")
    response = ChatMessage(role="assistant", content="普通正文", metadata={"pet_emotion": "happy"})
    async def reply(**kwargs):
        return response
    async def events(**kwargs):
        yield ReplyEvent("completed", message=response)
    monkeypatch.setattr(win.chat_manager, "get_ai_response", reply)
    monkeypatch.setattr(win.chat_manager, "get_ai_response_events", events)
    monkeypatch.setattr("src.services.vision_service.describe_image_base64", lambda *a: "图片内容")
    asyncio.run(win._async_handle_image_message("图片", "fake") if entry == "image"
                else win._async_handle_message("测试"))
    win._update_pet_emotion.assert_called_once_with(response.metadata)
