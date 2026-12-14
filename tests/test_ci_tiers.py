# -*- coding: utf-8 -*-
"""全仓门禁: 每个测试文件都必须归到 ci.py 的某一档(2026-10-20)

由来: `scripts/ci.py` 把用例切成两档(快档进 pre-commit, 全档进 pre-push)。
分档表是**手写的** —— 手写的清单必然会和现实脱节: 新加一个
`tests/test_xxx.py`, 谁也不会记得回去改 FAST/KNOWN_SLOW, 于是 hook
**静默漏跑**它。没有这条门禁, 那次疏漏会一直潜伏到某天出事故。

口径:
  · 被检对象 = `tests/test_*.py` 的全部文件(不包含 conftest)。
  · 每文件必须**恰好**属于 FAST ∪ KNOWN_SLOW 之一, 不许两边都在, 也不许两边都不在。
  · 快档不许塞重活: 单个文件耗时由 ci.py 的预算管, 这里只钉"快档成员不建主窗口"这种
    结构性特征不现实, 所以改为钉**数量与名单的稳定性** —— 名单变了就红, 逼人显式改表。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import ci  # noqa: E402  —— 被测对象就是它


def _test_files():
    d = os.path.join(ROOT, "tests")
    return sorted(f for f in os.listdir(d)
                  if f.startswith("test_") and f.endswith(".py"))


def test_every_test_file_is_classified():
    """没有文件掉在两档之外。新加测试必须显式归到某一档。"""
    files = set(_test_files())
    fast = set(ci.FAST)
    slow = set(ci.KNOWN_SLOW)

    unclassified = sorted(files - fast - slow)
    assert not unclassified, (
        f"这些测试文件没归到任何一档, 会被 hook 静默漏跑: {unclassified}\n"
        f"  请加进 scripts/ci.py 的 FAST(≤15s 的轻活) 或 KNOWN_SLOW(建窗口/动画/像素)"
    )

    ghost = sorted((fast | slow) - files)
    assert not ghost, (
        f"分档表里有已经不存在的文件, hook 会因找不到文件而红: {ghost}\n"
        f"  请从 scripts/ci.py 的 FAST/KNOWN_SLOW 里删掉它们"
    )


def test_no_file_sits_in_both_tiers():
    """同一文件不许两档都登记 —— 那会让 pre-commit 与 pre-push 跑同一批重活。"""
    both = sorted(set(ci.FAST) & set(ci.KNOWN_SLOW))
    assert not both, f"这些文件同时出现在 FAST 和 KNOWN_SLOW: {both}"


def test_fast_tier_stays_fast():
    """快档规模必须守住 —— 它唯一的卖点是"提交前忍得了"。

    上限按 2026-10-20 实测定: 39 个文件 / 268 用例 / 8.6s。留出余量到 55 个文件,
    再多就说明有人在往快档塞重活, 那时 pre-commit 会被抱怨到被绕开。

    2026-10-21 调到 56: 新增 `test_qq_responder.py`(8 用例 / 0.9s),
    它是纯异步 + 假件, 属于快档该收的轻活。**不是放宽标准** ——
    下次再加先看单文件耗时, 超过 1s 的往 KNOWN_SLOW 放。

    2026-10-21 再调到 57: 新增 `test_mood_shared.py`(6 用例 / 0.7s),
    纯服务层 + tmp_path, 不碰 Qt。同样按"先看耗时"的规矩收进来的。

    2026-10-21 调到 58: 新增 `test_shared_state.py`(6 用例 / 0.6s),
    生活片段与认知块的跨实例门禁, 纯 tmp_path, 不碰 Qt。

    2026-10-21 再调到 59: 新增 `test_shared_state_batch3.py`(17 用例 / 0.85s),
    九个共享人设级服务的跨实例门禁, 纯 tmp_path, 不碰 Qt。

    2026-10-21 调到 60: 新增 `test_life_clock.py`(11 用例 / 0.72s),
    生活时钟门禁, 全假件(tmp 里的 *_life.json + FakeAPI/FakeMood), 不碰 Qt。
    按同一把尺子: 单文件 0.72s < 1s, 该收快档。

    2026-10-21 再调到 61: 新增 `test_mood_engine.py`(4 用例 / 0.70s),
    心情由事件推导 / 寂寞不再是写入 / 重启不擦掉她自己的生活,
    纯 MoodEngine + tmp_path, 不碰 Qt。

    2026-10-21 再调到 62: 新增 `test_proactive_share.py`(12 用例 / 0.85s),
    分享素材来自生活事件 + 没人理就收敛, 全假件(tmp 里的 *_life.json +
    FakeMood), 不碰 Qt。按同一把尺子: 单文件 0.85s < 1s, 该收快档。

    2026-10-21 再调到 63: 新增 `test_life_busy.py`(9 用例 / 1.13s),
    "在忙"注入 + 连说两句才打断, 纯 LifeSimulator + tmp_path。
    比 1s 线高 0.13s, 全部是首次 import 生活模拟器那一片的开销(setup 0.98s /
    用例本身 0.01s); 它守的是"别让她装忙拖回复"这条红线, 从提交门禁里挪出去
    不划算。

    2026-10-22 再调到 64: 新增 `test_cross_contact_facts.py`(12 用例 / 2.4s),
    跨联系人社交事实的边界门禁, 全假件 + tmp_path, 不碰 Qt。2.4s 里约 2s 是
    `ChatManager` 首次 import, 用例本身 ~0.2s/条; 它守的是"不能说你说过什么",
    值得在 pre-commit 就拦住。

    2026-10-22 再调到 65: 新增 `test_qq_profile_sync.py`(11 用例 / 0.86s),
    自我形象同步的快照比对/尺寸闸门/断线/失败重试/pull 不覆盖本地五条语义,
    全假桥 + tmp_path。0.86s < 1s, 按同一把尺子该收快档。

    2026-10-22 再调到 66: 新增 `test_qq_reconnect_drain.py`(8 用例 / 3.5s),
    断线对账的"0→1 补发一次 / 稳定不重复 / 断着不发"三条语义。3.5s 里
    大头是 `src.gui.main_window` 首次 import(GUI 栈), 用例本身 ~0.1s/条;
    它守的是"断线时批的行不会烂在库里", 值得在 pre-commit 就拦住。

    2026-10-22 再调到 67: 新增 `test_l1_auto_reply.py`(15 用例 / 2.4s),
    L1 放权的"L0 不变 / 白名单才放行 / 群聊不自动 / 每轮同步钟 drain"
    四条语义。真 Outbox/ContactRegistry + 主窗方法体, 与 B2.4 同一套手法。

    2026-10-22 再调到 68: 新增 `test_chat_text_postprocess.py`(15 用例 / ~2.2s),
    chat_manager 拆分批 2 的配对快照: `_humanize_response` 拆进
    `src/core/chat_parts/text_postprocess.py` 前后逐字节一致。纯正则/字符串,
    不 import Qt, 按同一把尺子该收快档。

    2026-10-22 再调到 69: 新增 `test_chat_game_misc.py`(13 用例 / ~0.8s),
    chat_manager 拆分批 3 的拆前基线快照: 游戏知识过期判定/队友语音去重/
    屏幕摘要/导出/所有会话五组纯逻辑, 不 import Qt。

    2026-10-22 再调到 70: 新增 `test_main_window_split.py`(4 用例 / 2.9s),
    main_window 拆分批 1 的归位/可达/棘轮/漏导入四条判据。2.9s 里约 2.5s 是
    `src.gui.main_window` 首次 import(GUI 栈), 用例本身一条 <0.05s —— 与
    `test_qq_reconnect_drain.py` 同一种账。它守的是"搬走的方法在 MainWindow
    上照样可达"(启动期 AttributeError)与"mixin 没有漏导入的名字"(被
    `except Exception: pass` 吞掉的 NameError), 两条都值得在 pre-commit 拦住。
    2026-10-22 再调到 72: 新增 B2.2 两条 —— `test_sticker_sync.py`(21 用例 /
    ~1.0s, 全假桥 + tmp_path) 与 `test_sticker_outbound.py`(18 用例 / ~3.9s,
    真 Outbox + 假桥 + monkeypatch 取图)。前者守 md5 幂等 / 缺字段不硬凑 /
    prune 只删自己的 / 失败不推进; 后者守标签切成独立行 / 顺序不颠倒 /
    原生 mface 优先 / 没图退回文本。3.9s 里大头是 `src.gui.main_window`
    首次 import(GUI 栈), 与 `test_qq_reconnect_drain.py` 同一种账。
    两者都直接关系到"发错话/发成图"这类线上可见的错误, 值得在 pre-commit 拦住。
    2026-10-22 再调到 73: 新增 `test_contact_roster.py`(19 用例 / ~1.1s,
    真 sqlite 临时库 + 真 bridge 跑 handle_event/drain_once)。守入站建档的三条
    边界: 建档不提升权限 / 不覆盖已有的名字 / 群消息归说话人不归群。它是
    "表在、门禁绿、功能不生效"那类事故的防线 —— contacts 从 B1 P0 起零写入
    整整一个周期, 而当时全量门禁是绿的。
    2026-10-23 再调到 74: 新增 `test_emotion_trend_interface.py`(10 用例 /
    ~0.7s, 纯 dataclass 假件, 不碰 Qt)。守 QQ 路径把 `EmotionTracker` 当
    `emotion_trend` 传进提示构建的两颗雷: 空历史 fallback 调 `describe_trend()`
    会 AttributeError(群里直接不回复), `current` 缺失被静默吞成"情绪标签永远
    空串"。两者都只在**真 ChatManager + 真 contact_context** 组合下才现形,
    值得在 pre-commit 拦住。
    2026-10-23 调到 75: 新增 `test_qzone_publisher.py`(9 用例 / ~0.7s, 假桥
    假生活模拟器, 不碰 Qt)。守 B4 发说说的三条边界: 一天一条、窗口外不发、
    发送失败时素材不许被 mark_shared 吃掉。
    2026-10-23 调到 76: 新增 `test_qq_voice.py`(8 用例 / ~0.9s, 假 ChatManager
    + 真 sink/outbox, 不碰 Qt)。守 B4 语音的三条边界: 该发才发(探活 + 频率闸)、
    合成失败必须补投文字、隐私闸命中整条不发。

    2026-10-24 调到 80: 修 P0 时新增四个轻文件 —— `test_auto_backup.py`
    (4 用例 / 0.75s)、`test_memory_fts_chinese.py`(5 用例 / 0.75s)、
    `test_logger_tree_wiring.py`(20 用例 / 0.64s)、
    `test_regenerate_entry_removed.py`(3 用例 / 0.67s)。四个都 <1s, 按同一把
    尺子该收快档: 它们守的恰好是三条"绿着绿着就悄悄坏了"的语义 —— 备份
    5 个月没跑过一次、2 字词永远搜不到、QQ 桥整条链的 INFO 全丢。数量到 80
    的同时实测快档总耗时仍在预算内(见 `scripts/ci.py` 的 FAST_BUDGET_S=60)。

    2026-10-24 再调到 82: 新增 `test_health_and_outbox_retry.py`(21 用例 /
    1.2s) 与 `test_single_instance.py`(18 用例 / 0.9s), 都不碰 Qt。**不是
    放宽标准** —— 前者的 1.2s 是被这条门禁自己抓出来的: 初版用
    `socket.create_connection(timeout=0.6)` 探两个没人听的端口, 实测整个文件
    7.9s, 改成读系统监听表(psutil)后降到 1.2s。它守的是"发失败的话从界面上
    消失"与"备份过期没人看得见"; 后者守的是 release 误删他人锁、PID 复用。
    两条都是静默失效, 值得在 pre-commit 拦住。

    2026-10-24 调到 83: 新增 `test_build_packaging.py`(16 用例 / 0.9s),
    纯静态 AST + tmp_path, 不碰 Qt 不建窗口。它守的是**发布包不许带用户的
    真实私聊**(实测老 build.bat 打出的包里 926 条 messages + 非空 deepseek
    key) —— 这种事故只有构建时才知道, 而构建不会天天做, 只能靠门禁盯住
    spec/脱敏/备份这三处实现。1 个文件的量, 换"发出去的包不泄私"很划算。

    2026-10-24 调到 84: 新增 `test_prompt_budget_gate.py`(5 用例 / 0.8s),
    纯逻辑不碰 Qt。它守的是**记忆段必须真的到模型眼前**——旧 P2 断尾裁剪
    把银狼(底座≈3022 tok/预算3200)的记忆一轮不落地全裁掉且只有 debug 日志,
    上游调检索召回全白调。守的就是"汇合点裁剪必须可见"这件事本身。

    2026-10-24 调到 85: 新增 `test_prompt_audit_store.py`(6 用例 / 0.9s,
    批次 0-1), 纯逻辑 + tmp_path。它守装配台账的滚动裁剪与"观测件坏了
    不拖聊天", 以及健康面板必须把"哪段没到模型"亮出来——健康检查目前
    全软警, 台账是唯一的常态记录。

    2026-10-24 调到 87: 新增 `test_companion_quality.py`(7+1xfail / 1s)
    与 `test_memory_recall_e2e.py`(3 / 1s), 批次 1 质量门禁 Layer1+3,
    纯逻辑 + tmp 库不碰 Qt。这是本仓**首批对话质量门禁**(此前 1181 条
    用例全部管管线与像素): 旧记忆必须到 prompt / de_ai 不得改坏人设语气 /
    漂移检测器不瞎 / 召回专项回归网。xfail 钉住已登记的召回缺口
    (keyword_extractor 跨词粘连, 批次 3a 解决)。

    2026-10-24 调到 88: 新增 `test_puresis_core.py`(16 / 1s), 批次 2a
    核心宿主。纯逻辑 + 假桥假发送器 + tmp_path, 不碰 Qt 不开真套接字。
    它守"关掉 GUI 她还在": tick 语义与 GUI 逐拍对齐 / gui 与 core 两把
    角色锁共存 / DETACHED 拉起 / core.enabled 回退开关 / 拓扑断言。
    2026-10-25 调到 89: 新增 `test_content_intake.py`(8 用例 / 1s, 批次 6a),
    纯逻辑 + tmp_path。它守"她今天真的在看东西"——OpenBiliClaw 素材
    入库/滚动裁剪/不可用时静默 noop(观测件纪律)/prompt 摄入段必须 P1。
    2026-10-25 调到 90: 新增 `test_batch4_hygiene.py`(3 用例 / 0.7s,
    批次 4), 纯逻辑。阻断级清单（库/备份/密钥）是"无人值守自动发"的
    前提，动它要有事故依据；状态文档滞后 >25 笔提交即红——收尾的
    第三件事从自觉变门禁。
    2026-10-25 调到 91: 新增 `test_persona_dafeiyu.py`(9 用例 / 1.3s,
    批次 5e), 纯逻辑 + tmp_path。它守大肥鱼入库：加载白名单/定稿三点
    真的进 prompt/语言技能不静默回落银狼（串腔）/采样参数/生活日程/
    edge-tts 路由。5a 多人设起步前，她的每一根线都要已接好。
    2026-10-26 调到 92: 新增 `test_proactive_qq.py`(11 用例 / 0.7s,
    她先开口), 纯逻辑。它守「所有判断归她」——观察员只记账不拍板
    (AST 拓扑断言)/群渠道物理存在性/群求助频控/owner_uin 空短路/
    渠道自选解析。护栏管节奏, 剧本无人有。
    2026-10-26 调到 93: 新增 `test_qq_vision.py`(6 用例 / 0.7s, 批次 C
    看图), 纯逻辑 monkeypatch。它守她看得见图——描述进上下文/失败
    降级占位不炸聊天/表情包段不重复描述。
    2026-10-26 调到 94: 新增 `test_bili_direct.py`(6 用例 / 0.7s,
    内嵌直连摄入), 纯函数纯逻辑。它守 wbi 签名(mixin 全量钉死)/
    B站条目解析不编内容/网络死空表不抛/链路一环炸换下一环。
    2026-10-26 调到 95: 新增 `test_wishlist.py`(19 用例 / 0.9s,
    设计稿 §D 她想要东西), 纯逻辑 + tmp_path。它守四条护栏——
    条目必有出处(G-W1, 模型编的东西进不了清单)/判断与状态翻转出自
    生成侧结构化输出、模块内无关键词规则表(G-W2)/愿望仍过一次
    ProactiveSystem 全套护栏(G-W3)/能力止步于文本(G-W4)。
    外加两条**接线**门禁: 摄入落库后 core 真的喊她看、回复后真的判答复
    ——"写了没人调"是本仓反复踩过的那类静默失效。
    2026-10-26 调到 96: 新增 `test_reminders.py`(21 用例 / 1.0s,
    她记着到点提醒, 应用内 + QQ 双出口), 纯逻辑 + tmp_path。它守四条
    护栏——时间必须真实可用(G-R1, 过去/相对/超 30 天一律丢弃, 哑弹不许
    进台账)/判断出自生成侧、模块内无关键词规则表(G-R2)/一条只发一次
    (G-R3, 两进程 O_EXCL 抢执行权、失败回等待、连续失败放弃)/出口归
    调用方(G-R4, 模块不 import 任何网络/QQ 客户端)。外加四条接线门禁:
    回复后真的挂判定、core 拍钟真的跑 run_due、GUI 真的有提醒定时器、
    真调 maybe_record 台账真的落了 —— 双出口的要求写在用户那句
    「应用内和qq都要」里, 两边都得有真人接线才算做完。
    2026-10-27 调到 98: 新增 `test_tools_spec.py`(15 用例 / 1.0s, 工具规格
    与危险闸) 和 `test_tool_loop.py`(12 用例 / 1.0s, 工具循环)。前者守
    "danger 标签必须落到行为上"——destructive 级默认拒, 要主人显式打开
    `PURESIS_TOOL_ALLOW` 才跑; 后者守"先看一眼再决定"的多拍边界: 步数上限、
    同名同参不重跑、参数坏了回给她改、跑完没正文要补一句、不就地改调用方
    messages。两者都是纯逻辑 + 假 api_client, 不联网。
    2026-10-27 再调到 101: 新增 `test_builtin_web.py`(22 用例 / 3.9s, 假网络)、
    `test_memory_usage_loop.py`(12 用例 / 1.0s, 回访闭环)、
    `test_memory_fuzzy_gate.py`(3 用例 / 1.0s, 模糊题)。合计 +6s。
    2026-10-27 调到 108: 去脚本化第二批新增 7 个纯逻辑门禁
    (`test_audit_clean` / `test_tool_audit` / `test_permissions` /
    `test_qzone_requests` / `test_builtin_qzone` / `test_identity_unification` /
    `test_proactive_peers`)，36 用例合计 2.6s，单文件均 <1s；按同一把尺子收快档。
    2026-10-27 再调到 110: 补登记同批的 `test_future_tasks`(6 用例, sqlite
    台账纯逻辑) 和 `test_skills`(5 用例, tmp_path 技能包)，11 用例 2.2s。
    2026-10-28 调到 111: `test_lookup_tools`(9 用例 / 2.0s, 主动查两件
    search_memory / read_group_history，真 sqlite 无网络)。
    2026-10-28 再调到 112: `test_qq_line_upgrades`(10 用例 / 1.0s, QQ 线
    五件升级：收包健康/引用/分条/黑话/转发，假桥无网络)。
    2026-10-28 调到 113: `test_prompt_budget_gate` 下半场拆成
    `test_context_budget`(8 用例，messages 侧水位闸) —— 用例原样搬家，
    净耗时 0s，换来文件名与守的对象一一对应(context_budget.py 的门禁
    索引不再悬空)。
    2026-10-29 调到 115: `test_path_utils_fallback`(4 用例 / 0.6s, 落点
    回落可观测性) + `test_tray_badge`(4 用例 / 0.4s, QPixmap 叠徽章)。
    两个都是纯函数级、不建窗口, 合计 +1.0s, 快档仍在 40s 量级。
    2026-10-29 调到 116: `test_knowledge_graph.py`(24 用例 / 1.3s, sqlite tmp_path
    造库 + 纯力导向布局, 不建窗口) —— 守记忆↔实体的图数据，不碰 GUI。
    `test_graph_panel.py`(8 用例) 因为建 offscreen 窗口 + grab 像素, 按同一把尺子
    进了 KNOWN_SLOW(全档), 不进快档。
    2026-10-29 调到 120: 模拟层批次 2 的四个文件(`test_sim_tool_markup` /
    `test_sim_judge` / `test_sim_matrix` / `test_sim_regress`, 共 57 用例 / 1.2s,
    纯标准库 + tmp_path) —— 标记协议、裁判机械层、场景矩阵、回归断言。
    `test_sim_driver.py` 仍留在 KNOWN_SLOW: 它要 import 整条 src 链路。
    2026-11-02 调到 121: `test_tools_dsh.py`(21 用例 / 2.2s, 假进程 + tmp data
    根, 不联网不起真进程) —— 守 dsh 外部 agent 工具的 owner_only / cwd 边界 /
    状态机措辞。快档累计仍在 40s 量级。
    2026-11-02 调到 122: `test_tools_comfy.py`(19 用例 / 2s, server_up 与
    _post 全被 monkeypatch, state 落 tmp data 根) —— 守 UI 格式到 API 格式的
    那一层: 控件对位(含 BDGROUP/COMFY_DYNAMICCOMBO_V3)、meta 节点丢弃、
    timeline_data 里的提示词改写。快档累计仍在 40s 量级。
    2026-11-03 调到 123: `test_persona_puresis_lang.py`(11 用例 / 1.9s, 纯字符串
    断言, 不起窗口) —— 守 PR 语言层的三件事: 不拿数字安慰人、招牌台词与
    default_personas 定稿同源、沉默是正式选项。它原来是全仓唯一没有门禁的
    人设配置, 改坏了没人知道。快档累计仍在 40s 量级。
    2026-11-03 再调到 124: `test_qq_multi_bridge.py`(23 用例 / 1.4s, 不起套接字,
    桥都用 listen_port=0 且不 start) —— 守 QQ 多开的语义: 没有 qq_bridges
    时单桥逐字节不变(含 build_bridge 配错抛 ValueError), 有多条时一台一个号、
    坏一条不连坐、状态文件按 persona 隔离; 另外三处"各认各的号"也钉在这里
    (`raw_settings_for_persona` 按角色取放权配置、`select_bridge` 选路由、
    `claim_next(accept=)` 只认领自己那行 outbox)。最后四例钉归属:
    发说说器一台一个、主动消息的身份跟号走不跟桌面会话走、`proactive_tick`
    问遍每个号、**她的号没连上时发说说请求攒着而不是借主桥代发**。
    快档累计仍在 40s 量级。

    2026-11-03 再调到 125: `test_bridge_control.py`(15 用例 / 1.4s, 纯 sqlite +
    假桥, 不起套接字) —— 角色卡上那个「接上 QQ」按钮: 点按钮只往 `bridge_requests`
    落一条请求(界面里直接 start 会和 core 抢端口)、`strict_settings_for` 取不到
    那个角色就报错**不回落主桥**(回落 = 拿银狼的 token/uin 冒充大肥鱼)、接上以后
    四张并行列表等长补齐(否则 tick 里下标错位)、端口撞车要说清是谁占的、
    主桥不许从界面断(老的 `stack.bridge/sender/settings` 都指着它)。

    2026-11-04 同一个文件补到 17 用例: 这一拍取请求前必须 `config_manager.reload()`
    —— 界面是另一个进程, 填的号只落在磁盘上, core 那份是启动时的快照; 不重读就
    拿旧 token 建桥(实测连报三次「qq_bridge.token 必填」, 端口一次没监听起来)。
    空拍不重读, 别为 5 秒一次的 tick 白读文件。

    2026-12-10 调到 128: 按大肥鱼 QQ 生态复刻, 一口气加了三个纯离线工具文件
    —— `test_tools_fun.py`(58 用例 / 1.6s, 算数/换算/运势/塔罗/冷笑话/古诗)、
    `test_tools_games.py`(26 / 0.8s, 猜数字/炸弹/接龙/wordle/21 点, 状态全在内存)、
    `test_tools_life.py`(25 / 0.7s, 引用/汇率/番茄钟/转盘)。三个都不联网、不碰
    Qt、不起子进程, 单文件耗时都在 1s 上下, 按同一把尺子该收快档。快档累计仍在
    45s 量级。

    2026-12-11 调到 136: 记忆改造六批新门禁 —— `test_fact_key.py`(单值槽位推导)、
    `test_memory_kind_column.py`(S1 摘要/原话读 kind 列)、
    `test_memory_rule_path_off.py`(S5′ 规则路径关闭 + 每日 8 条配额)、
    `test_memory_contract.py`(S8 注入契约)、`test_memory_trace.py`(S9 召回轨迹)、
    `test_memory_s3_grouping.py`(S3 同键旧值降权)。实测 6 文件 46 用例合计 1.61s
    (--durations 实测, 最慢 setup 1.15s 是 fact_key 的 import 链), 全是纯逻辑 +
    tmp_path, 不碰 Qt 不联网; 按"先看耗时"的规矩该收快档。快档累计仍在 45s 量级。

    2026-12-11 调到 137: 第 1B 批新增 `test_memory_write_dedupe.py`(3 用例 /
    1.3s, tmp_path 造库 + 纯 difflib)。fast 档实测 1751 用例 42.7s，离 90s
    预算还远，加一个文件不改变"提交前门禁够快"的结论。

    2026-12-11 调到 138: 第 1C 批新增 `test_perf_turn_log.py`(3 用例,
    tmp_path 落 jsonl，不建窗口)。

    2026-12-13 调到 139: 第 2A 批增加 test_memory_write_single_owner.py，
    6 个用例，AST 扫描约 0.6 秒，不导入业务模块。

    2026-12-14 调到 140: 第 2B 批增加 test_entity_extraction.py，假模型和临时库。

    2026-12-14 调到 147: 2F 新增每日仲裁与独立配对边界测试。
    2026-12-14 调到 145: 2E 新增端到端、边界、实体样例和回填。
    2026-12-14 调到 141: 第 2C 批新增 test_memory_lifecycle.py。
    """
    assert len(ci.FAST) <= 147, (
        f"快档文件数 {len(ci.FAST)} 超过上限 147 —— 提交前门禁已经慢到会被绕开。"
        f"请把重活挪进 KNOWN_SLOW。"
    )
    assert ci.FAST_BUDGET_S <= 90, (
        f"快档耗时预算 {ci.FAST_BUDGET_S}s 过大: 提交前门禁超过 90s 就没人愿意等了"
    )


def test_baseline_file_matches_known_tiers():
    """基线文件里的档位名必须是 ci.py 认得的 —— 拼错了棘轮会永远读不到值。"""
    p = os.path.join(ROOT, "scripts", "ci_baseline.json")
    if not os.path.exists(p):
        return                      # 还没建立基线不算错(ci.py 会提示)
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    unknown = sorted(set(data) - {"fast", "full", "probe"})
    assert not unknown, f"基线里有未知档位 {unknown}, 只有 fast/full/probe 合法"
    for tier, rec in data.items():
        assert isinstance(rec, dict) and "passed" in rec, (
            f"基线 {tier} 段形状不对: {rec!r}, 应为 {{'passed': int, ...}}"
        )
        assert isinstance(rec["passed"], int) and rec["passed"] > 0, (
            f"基线 {tier}.passed 必须是正整数, 实际 {rec['passed']!r}"
        )


def test_hooks_are_executable_text():
    """hook 模板必须是能被 sh 直接跑的文本(不是空, 也不是 CRLF)。"""
    for name, body in ci.HOOKS.items():
        assert body.startswith("#!"), f"{name} 缺 shebang, sh 会拒绝执行"
        assert "scripts/ci.py" in body, f"{name} 没调用门禁脚本, 装了也白装"
        assert "\r\n" not in body, (
            f"{name} 含 CRLF —— Git for Windows 的 sh 会报 "
            f"'bad interpreter: /bin/sh^M', hook 直接失效"
        )
        assert "SKIP_CI" in body, (
            f"{name} 没有逃生阀 —— 没有逃生阀的门禁最终会被整个删掉"
        )


def test_gitattributes_pins_hooks_to_lf():
    """`.gitattributes` 必须把 .githooks/* 钉成 LF。

    本机 core.autocrlf=true。没有这条规则的话, **checkout 时** hook 会被转成 CRLF,
    sh 读到 "#!/bin/sh^M" 报 bad interpreter —— 但 git 只是警告一行然后继续,
    提交照过。门禁就这样静默失效了, 而且换台机器/重新 clone 才复现, 极难查。
    """
    p = os.path.join(ROOT, ".gitattributes")
    assert os.path.exists(p), (
        ".gitattributes 不存在 —— core.autocrlf=true 会让 hook checkout 成 CRLF 而静默失效"
    )
    with open(p, encoding="utf-8") as fh:
        lines = [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    hook_rule = [ln for ln in lines if ln.startswith(".githooks/")]
    assert hook_rule, "缺 `.githooks/* text eol=lf` 规则"
    assert any("eol=lf" in ln for ln in hook_rule), (
        f".githooks 规则没钉 eol=lf: {hook_rule} —— hook 会在 checkout 时变 CRLF"
    )


def test_installed_hooks_on_disk_are_lf():
    """已装到磁盘上的 hook 必须真的是 LF —— 模板对不代表落盘对。"""
    for name in ci.HOOKS:
        p = os.path.join(ROOT, ".githooks", name)
        if not os.path.exists(p):
            continue                    # 还没 --install-hooks, 不算错
        with open(p, "rb") as fh:
            raw = fh.read()
        assert b"\r\n" not in raw, (
            f"{p} 落盘成了 CRLF(sh 会报 bad interpreter)。"
            f"跑一次 python scripts/ci.py --install-hooks 重新写。"
        )
        assert raw.strip(), f"{p} 是空文件"


def test_preflight_catches_unwritable_dirs():
    """预检必须真的会报错 —— 沙箱下 data/ 写不了时, ci.py 要返回"环境未就绪"
    而不是把 sqlite 的假红算到用例头上。"""
    ok, problems = ci._preflight()
    # 本条断言的是**判定形状**: 无论当前环境好坏, problems 必须是与 ok 一致的列表。
    assert isinstance(problems, list)
    if ok:
        assert not problems
    else:
        assert problems, "ok=False 却没给出任何原因, 用户没法修"


def test_counts_parser_reads_pytest_summary():
    """数量棘轮靠解析 pytest 的 summary 行 —— 换个 pytest 版本解析失灵就会静默放行。"""
    sample = ("........................  \n"
              "1 failed, 584 passed, 3 skipped, 83 warnings in 124.90s (0:02:04)\n")
    got = ci._counts(sample)
    assert got is not None, "解析不出计数 —— 棘轮会静默放行"
    assert got.get("passed") == 584, got
    assert got.get("failed") == 1, got
    assert got.get("skipped") == 3, got

    sample2 = "268 passed in 8.61s\n"
    got2 = ci._counts(sample2)
    assert got2 == {"passed": 268}, got2

    assert ci._counts("no summary here") is None, (
        "没有 summary 行时必须返回 None(让棘轮报「无法核对」), 不能返回空 dict 冒充通过"
    )


def test_missing_conditional_only_counts_absent_capabilities():
    """棘轮归一化(2026-10-29): 缺能力才扣, 有能力的档位那条用例必须计入基线。

    事故背景: 低完整性会话 / 无开发者模式的 Windows 建不了符号链接,
    test_config_security.py 那条按设计 skip → passed 少 1 → 棘轮判红。
    夜间编排会把「环境失败」记成「用例退化」, 进而误判修复无效。
    """
    assert ci._missing_conditional({"symlink": 1}, {"symlink": True}) == 0
    assert ci._missing_conditional({"symlink": 1}, {"symlink": False}) == 1
    assert ci._missing_conditional(None, {"symlink": False}) == 0, (
        "旧基线没有 conditional 这一节时必须按 0 处理, 否则老仓一升级就全红"
    )
    assert ci._missing_conditional({"unheard_of": 3}, {"symlink": True}) == 0, (
        "能力名没被 _capabilities 探测到时按「有」处理, "
        "否则新增一个能力名会把所有已部署环境判红"
    )


def test_capabilities_reports_symlink_boolean():
    """能力探测必须给布尔 —— 探不到要静默记 False, 抛异常会让门禁在受限环境直接崩。"""
    caps = ci._capabilities()
    assert isinstance(caps, dict), caps
    assert "symlink" in caps, caps
    assert isinstance(caps["symlink"], bool), caps
