# -*- coding: utf-8 -*-
"""普瑞赛斯 · 测试门禁（CI 的本地等价物, 2026-10-20）

用法:
    python scripts/ci.py                 # 快档(提交前用)
    python scripts/ci.py --tier full     # 全档(推送前/发版前用)
    python scripts/ci.py --tier probe    # 配对渲染探针(仅 windows 平台)
    python scripts/ci.py --install-hooks # 装 git hook(core.hooksPath=.githooks, 需管理员)
    python scripts/ci.py --update-baseline
    python scripts/ci.py --list          # 列出两档的成员文件

为什么不是云端 CI:
    这套门禁**无法**在通用 runner 上跑, 三条硬约束写死在本机 ——
      ① 像素门禁依赖本机字体度量与 Qt6 的 offscreen 渲字行为, 换机器数值全变;
      ② src/ 直接 import torch(cu124)/llama_cpp(CUDA 轮子)/vosk/pyaudio, 全是
         Windows + CUDA 二进制, 装不成 Linux runner 的等价物;
      ③ 依赖 8GB 显存(游戏模式 VLM)与真实麦克风设备。
    所以"CI"在这里 = 一个**可脚本化、可被 git hook 自动触发、失败即阻断提交**的
    本地门禁。判据与云端 CI 一致: 退出码 + 数量棘轮 + 失败用例清单落盘。

退出码: 0 通过 / 1 用例失败 / 2 环境未就绪(缺依赖、目录不可写) / 3 用法错误
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
BASELINE = ROOT / "scripts" / "ci_baseline.json"

# 本仓 cwd 含中文, 而 Windows 控制台默认代码页是 936(GBK): 直接 print 中文/emoji 会
# UnicodeEncodeError, 门禁还没开始跑就先炸 —— 那等于没有门禁。这里把 stdout/stderr
# 强制成 UTF-8 且 errors='replace'(宁可显示成 ? 也不许中断判定)。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:                    # noqa: BLE001 —— 老解释器/被重定向的流
        pass

# ── 快档成员: 提交前 ≤15s 跑完 ────────────────────────────────────────────
# 口径(2026-10-20 实测): 不 import PyQt 的用例(~10s) + 几个不建窗口的 Qt 文件。
# **不在本表也不在 KNOWN_SLOW 的测试文件会让 tests/test_ci_tiers.py 变红** ——
# 新增测试必须显式归到某一档, 否则 hook 会悄悄漏跑它。
FAST = (
    # 纯逻辑/契约/AST 门禁(不碰 Qt, 不建窗口)
    "test_api_client_stream.py",
    # 2026-10-30 情绪→参数接线：两条都是纯逻辑，不碰 Qt
    "test_behavior_profile.py",
    "test_homeostasis.py",
    "test_chat_manager.py",
    "test_de_ai_processor.py",
    "test_config.py",
    "test_config_security.py",
    "test_contact_isolation.py",
    # 入站建档的三条边界（建档不提升权限 / 不覆盖名字 / 群聊归说话人）。
    # 守的是"表在、功能不生效"那类事故：B1 P0 起 contacts 零写入整整一个
    # 周期，门禁全绿但「你认识的人」段永远是空的。
    "test_contact_roster.py",
    "test_contacts.py",
    "test_core_memory.py",
    "test_crash_digest.py",
    "test_crash_log_rotation.py",
    "test_de_ai_emoji.py",
    "test_design_tokens.py",
    "test_fact_extractor.py",
    "test_game_knowledge_proactive.py",
    "test_game_mode.py",
    "test_game_vision.py",
    "test_get_ai_response_smoke.py",
    "test_image_source.py",
    "test_insights_and_semantic_merge.py",
    "test_life_simulator.py",
    "test_life_clock.py",
    "test_life_busy.py",
    "test_memory_admin.py",
    "test_memory_eval_harness.py",
    "test_modernization_a3.py",
    "test_modernization_a5.py",
    "test_modernization_p0.py",
    "test_memory_owner_write.py",
    "test_modernization_p2.py",
    "test_modernization_sdk.py",
    "test_mood_shared.py",
    "test_mood_engine.py",
    "test_proactive_share.py",
    "test_shared_state.py",
    "test_shared_state_batch3.py",
    "test_no_dead_imports.py",
    "test_no_glow_ghost.py",
    "test_no_shadowed_methods.py",
    "test_owner_facts.py",
    # 情感接口一致性: EmotionTracker 与 EmotionTrend 可互换, 且经 ContactContext
    # 走一遍真机链路不抛 (2026-10-23 群里说话炸 describe_trend 的回归门禁)
    "test_emotion_trend_interface.py",
    "test_pet_emotion.py",
    # 预算汇合点: 四人设记忆必到场 / 裁剪必 WARNING / 逐段不连坐 /
    # 预算随底座放大 / contact_hint 不重复 (2026-10-24 银狼记忆从未到场事故)
    "test_prompt_budget_gate.py",
    # 上下文预算: messages 侧水位闸 —— emoji 计价/切轮保 system 与末轮/
    # 保底轮数/窗口表与本地 32K (2026-10-28，自 test_prompt_budget_gate 拆出)
    "test_context_budget.py",
    # 装配台账 + 健康面板读数: 滚动裁剪 / 落盘失败不拖聊天 / 裁剪必上面板 (批次 0-1)
    "test_prompt_audit_store.py",
    # 质量门禁 Layer1+3 (批次 1): 回放到 prompt 边界 + 后处理不破坏人设 +
    # 漂移检测器不瞎 + 记忆召回专项 —— 本仓首批"对话质量"门禁
    "test_companion_quality.py",
    # 信息摄入(批次 6a): 素材入库/滚动/降级noop/prompt P1段 —— 她的眼睛
    "test_content_intake.py",
    # 批次4卫生: 健康分级(阻断级清单钉死) + 状态文档滞后门禁
    "test_batch4_hygiene.py",
    # 批次 5e: 大肥鱼入库 —— 加载白名单/定稿三点进 prompt/语言技能不回落
    # 银狼(串腔事故)/采样参数/生活日程/edge-tts 路由 (2026-10-25)
    "test_persona_dafeiyu.py",
    # 普瑞塞斯语言层校准 (2026-11-03): 不报数字做关心 / 台词与
    # default_personas 定稿同源 / 沉默是正式选项 / 不涨成第二份人设
    "test_persona_puresis_lang.py",
    # 她先开口 (2026-10-26): 观察员只记账不拍板/群渠道物理存在性/
    # 群求助频控/渠道自选解析 —— 所有判断归她, 护栏管节奏
    "test_proactive_qq.py",
    # 批次 C 看图 (2026-10-26): 描述进上下文/失败降级占位/sticker 不重复
    "test_qq_vision.py",
    # 内嵌直连摄入 (2026-10-26): wbi签名/解析/链路兜底 —— OpenBiliClaw 功能内嵌
    "test_bili_direct.py",
    "test_memory_recall_e2e.py",
    # 核心宿主(批次 2a): tick语义/角色锁共存/拉起命令/回退开关/拓扑 —— 她不依赖窗口活着的门禁
    "test_puresis_core.py",
    "test_prompt_owner_baseline.py",
    "test_realtime_info.py",
    "test_qq_bridge.py",
    "test_qq_responder.py",
    # QQ 多开(2026-11-03): 单桥语义不变 / 一个号一个桥 / 坏一条不连坐 / 状态文件按 persona 分
    "test_qq_multi_bridge.py",
    # 角色卡「接上 QQ」(2026-11-03): 点按钮只写请求不就地起桥 / 严格取号不借号 /
    # 起桥后四张列表等长 / 端口撞车说清是谁占的 / 主桥不许在这里断
    "test_bridge_control.py",
    # B4 语音消息: 该发才发 / 合成失败补投文字 / 隐私闸整条不发 (2026-10-23)
    "test_qq_voice.py",
    # B4 发说说: 一天一条 / 窗口外不发 / 发送失败素材留着 (2026-10-23)
    "test_qzone_publisher.py",
    "test_qzone_requests.py",
    "test_builtin_qzone.py",
    # 身份打通 / 主动私聊 / 权限 / 审计（2026-10-27）
    "test_identity_unification.py",
    "test_proactive_peers.py",
    "test_permissions.py",
    "test_tool_audit.py",
    "test_audit_clean.py",
    # 定时任务 / 技能包（2026-10-27，纯逻辑 sqlite/tmp_path，11 用例 2.2s）
    "test_future_tasks.py",
    "test_skills.py",
    # 主动查两件：search_memory / read_group_history（2026-10-28，纯逻辑）
    "test_lookup_tools.py",
    # QQ 线五件升级：收包健康/引用/分条/黑话/转发（2026-10-28，纯逻辑）
    "test_qq_line_upgrades.py",
    "test_relative_time_inject.py",
    "test_self_image.py",
    "test_semantic_memory.py",
    "test_source_trust.py",
    "test_sticker_timing.py",
    "test_user_profile_guard.py",
    "test_voice_health.py",
    "test_voice_loopback.py",
    "test_write_gate.py",
    # 碰 Qt 但不建主窗口/不动画, 单文件 <0.5s
    "test_avatar_gui.py",
    "test_glass_decor.py",
    "test_layout_breakpoints.py",
    "test_modernization_dpi.py",
    "test_modernization_dpi_bitmaps.py",
    "test_modernization_optional_deps.py",
    # 打包可启动性: 全静态 AST + 三个小 subprocess 探针, 单文件 ~1s
    "test_packaging_launch.py",
    "test_speech_routing.py",
    # 门禁自身的门禁: 只读 ci.py 的表, 不跑任何用例(单文件 <0.1s)
    "test_ci_tiers.py",
    # 落点回落可观测性: 全 monkeypatch, 不碰 Qt, 4 条 <1s
    "test_path_utils_fallback.py",
    # 托盘未读徽章: 只碰 QPixmap 不建真托盘, 4 条 <1s
    "test_tray_badge.py",
    # 跨联系人社交事实: 全假件 + tmp_path, 不碰 Qt
    # (2.4s 里约 2s 是 ChatManager 首次 import, 12 条用例本身 ~0.2s/条)
    "test_cross_contact_facts.py",
    # 自我形象同步(B2.3): 全假桥 + tmp_path, 不碰 Qt。11 条用例 0.86s,
    # 守"本地改动才推/断线不发/失败不推进/pull 不改本地"四条语义。
    "test_qq_profile_sync.py",
    # 断线对账(B2.4): 8 条用例, 主窗方法体 + 真 Outbox/QqSender。
    # 3.5s 里大头是 `src.gui.main_window` 首次 import(GUI 栈), 用例本身 ~0.1s/条。
    "test_qq_reconnect_drain.py",
    # L1 放权: 15 条用例, 真 Outbox/ContactRegistry + 主窗方法体。
    # 守"L0 不变/白名单才放行/群聊不自动/每轮同步钟 drain"四条语义。
    "test_l1_auto_reply.py",
    # chat_manager 拆分批 3: 13 条快照探针, 拆前基线锁定, 逐参数 fail-loud。
    "test_chat_game_misc.py",
    # main_window 拆分批 1: 4 条归位/可达/棘轮/漏导入判据, 纯 AST + 一次 import。
    # 2.9s 里约 2.5s 是 `src.gui.main_window` 首次 import(GUI 栈), 用例本身
    # 一条 <0.05s —— 与 test_qq_reconnect_drain.py 同一种账。
    "test_main_window_split.py",
    # 收藏表情同步(B2.2): 21 条, 全假桥 + tmp_path, 不碰 Qt/网络。
    # 守"md5 幂等/缺字段不硬凑/prune 只删自己的/失败不推进"四条语义。
    "test_sticker_sync.py",
    # 收藏表情出站(B2.2): 18 条, 真 Outbox + 假桥 + monkeypatch 取图。
    # 守"标签切独立行/顺序不颠倒/原生 mface 优先/没图退回文本"四条语义。
    "test_sticker_outbound.py",
    # logger 树断链(2026-10-24): 19 条, 纯 logging + 读文件, 0.7s。
    # 守"src.* 的 INFO 真落盘"——修复前 QQ 桥整条链的 INFO 一条都进不了文件。
    "test_logger_tree_wiring.py",
    # 自动备份(2026-10-24): 按回复轮数触发 + 用 sqlite backup API(不是 copy2)。
    # 修复前 backup 只在切人设时检查, 而计数在每条回复 —— 5 个月没备份过一次。
    "test_auto_backup.py",
    # 记忆 2 字召回(2026-10-24): unigram 分词让"猫"这类单字词也能命中 FTS。
    "test_memory_fts_chinese.py",
    # 「重新生成」入口彻底移除(2026-10-24): 菜单项/槽函数/字面量都不许回来。
    "test_regenerate_entry_removed.py",
    # 健康自检 + outbox 重试/可见化(2026-10-24): 21 用例 / 1.2s。
    # 守的是三条"静默失效"——备份过期只在自检里看得见、发失败的话会从
    # 界面消失、探测无人监听的端口会白等(实测接线前 7.9s)。
    "test_health_and_outbox_retry.py",
    # 单实例锁(2026-10-24): 18 用例 / 0.9s，纯文件操作 + 假 ctypes。
    # 守的是 release 只删自己的锁、PID 复用被创建时间识破。
    "test_single_instance.py",
    # 打包自动化(2026-10-24): 16 用例 / 0.9s，全静态 + tmp_path。
    # 守的是"发布包不许带真实私聊/API 密钥"——实测老 build.bat 打出了
    # 926 条真实消息 + 非空 deepseek key 的包。
    "test_build_packaging.py",
    # 她想要东西(2026-10-26, 设计稿 §D): 19 用例 / 0.9s，纯逻辑 + tmp_path。
    # 守的是四条护栏——条目必有出处(G-W1)/判断出自生成侧无关键词表(G-W2)/
    # 愿望仍过 ProactiveSystem(G-W3)/能力止步于文本(G-W4)，外加两条
    # "写了没人调"的接线门禁（摄入后喊她看、回复后判答复）。
    "test_wishlist.py",
    # 到点提醒(2026-10-26, 应用内 + QQ 双出口): 21 用例 / 1.0s，纯逻辑 + tmp_path。
    # 守四条护栏——时间必须真能用(G-R1, 过去/相对/超 30 天一律丢弃)/
    # 判断出自生成侧无关键词表(G-R2)/一条只发一次且失败可重试(G-R3)/
    # 出口归调用方模块不碰网络(G-R4)，外加四条接线门禁（回复后判定、
    # core 拍钟跑 run_due、GUI 有提醒定时器、真调 maybe_record 真落库）。
    "test_reminders.py",
    # 工具规格与危险闸(2026-10-27): 15 用例 / 1.0s，纯逻辑。守的是
    # "danger 标签必须落到行为上"——safe 永远跑/confirm 默认跑/
    # destructive 默认拒到主人显式打开 PURESIS_TOOL_ALLOW(G-TS1~TS6)，
    # 外加规格自检（描述太短、schema 不是 object、参数缺 description、
    # 同名重复注册）与分组开关（computer 组不随升级自动出现）。
    "test_tools_spec.py",
    # dsh 外部 agent 工具(2026-11-02): 21 用例 / 2.2s，不联网、不起子进程
    # (假 _Proc + tmp data 根)。守三件"错了会真出事"的东西：owner_only 让群
    # 里看不见它(群消息会飞到别人屏幕上)/cwd 只能在 workspace 内(边界一破
    # 等于整个盘)/状态机四种措辞(把"还在跑"说成"跑完了"比说错失败严重得多)。
    "test_tools_dsh.py",
    # ComfyUI 工具(2026-11-02): 13 用例 / 2.4s，不起服务、不联网、不碰显卡
    # (server_up/_post 全被 monkeypatch，state 落 tmp data 根)。守的是 UI 格式
    # → API 格式那一层：控件顺序对位、seed 后面 control_after_generate 要跳过
    # (错一格服务端不报错，只是拿错的步数去跑)、连线的 link 要变成 [节点, 槽位]。
    "test_tools_comfy.py",
    # 手里有活的本地小工具(2026-12-10): 58 用例 / 1.6s，全离线。守的是
    # "算错/编错"这两类最丢人的错误——算数走 AST 白名单(不许 eval)、
    # 成语必须在词库里、运势同一个���同一天必须同结果。
    "test_tools_fun.py",
    # 带状态的小游戏(2026-12-10): 26 用例 / 0.8s，纯内存状态。守三件事:
    # 按群隔离(别把 A 群的局答给 B 群)、重复 start 不冲掉进行中的局、
    # 过期 30 分钟作废。
    "test_tools_games.py",
    # 生活琐事(2026-12-10): 25 用例 / 0.7s，不联网。守的是"说得像真的"
    # 那一类错——离线汇率漏掉免责句/语录查不到就编一个作者/番茄钟把剩余
    # 时间做成"每查一次少一秒"。
    "test_tools_life.py",
    # 过日子四件套(2026-12-10): 31 用例 / 3.4s，只碰临时目录。守的是"记错了
    # 还理直气壮"那一类——花了钱记成收入、02-29 在非闰年消失、重复签到加数、
    # 换个角色看见别人的账本。
    "test_tools_daily.py",
    # 群资料(2026-12-10): 12 用例 / 2.4s，假 bridge 不联网。守的是"装作查到了"
    # ——桥没连上/空列表/风控拦截都必须是一句人话而不是"群里没人"。
    "test_tools_group.py",
    # 工具循环(2026-10-27): 12 用例 / 1.0s，假 api_client 不联网。守的是
    # "先看一眼再决定"的多拍边界——步数上限(G-T1)/同名同参不重跑(G-T2)/
    # 参数坏掉回给她自己改(G-T3)/跑完没正文要补一句(G-T4)/provider 不支持
    # 就降级(G-T5)/不就地改调用方 messages(G-T6)/未知工具名回可用列表(G-T7)。
    "test_tool_loop.py",
    # 上网工具(2026-10-27): 22 用例 / 3.9s，假网络(monkeypatch _http_get)不联网。
    # 守的是 SSRF 闸(G-W1 七种内网地址全拒+DNS 解析出私网拒)/引擎兜底(G-W3
    # 必应挂换百度)/失败说人话(G-W2)/限额与剥壳(G-W4/W5)/空壳页是 fail(G-W6)，
    # 外加经正式 execute() 走闸门+审计的注册自检。
    "test_builtin_web.py",
    # 回访闭环(2026-10-27): 12 用例 / 1.0s，假网络+记忆落点钉 tmp。守的是
    # "真用上才强化"——检索只记遥测(G-MU1)/对账只认真用上(G-MU2)/宁漏勿误
    # 阈值(G-MU3)/检索加分换 used_count(G-MU4)/账只对一次(G-MU5)/episodic
    # 想起不计数(G-MU6)/抗遗忘换信号(G-MU7)/接线存在 AST(G-MU8)。
    "test_memory_usage_loop.py",
    "test_memory_loop_e2e.py",
    "test_usage_turn_boundaries.py",
    "test_entity_fixture_cases.py",
    "test_usage_backfill.py",
    # 模糊题门禁(2026-10-27): 3 用例 / 1.0s，走生产检索路径(假编码器不联网)。
    # 守的是"上次那个也要想得起来"——桥词模糊题词法棘轮(hit3 全中+MRR≥0.6)/
    # 纯指代词法理应落空(反证)/语义路补位捞到第 1 位(同义词组假编码器)。
    "test_memory_fuzzy_gate.py",
    # 记忆改造 2026-12-10 六批新门禁: 全部纯逻辑 / tmp_path 造库 / 假编码器，
    # 不建窗口不联网，合计 ~2s 一批。
    #   test_fact_key      —— 单值槽位推导(白名单只有 12 项；推不出返回 None)
    #   test_memory_kind_column —— S1 摘要/原话读 kind 列，不再靠「用户」前缀
    #   test_memory_rule_path_off —— S5′ 规则抽取整段关闭 + 每日 8 条配额落点
    #   test_memory_contract —— S8 注入契约(有内容才注入 / 段内顺序 / 每段只念一条)
    #   test_memory_trace  —— S9 retrieve_with_trace 的 suppressed/injected/reasons
    #   test_memory_s3_grouping —— S3 同键旧值降权(×0.6)不删、不同键不互顶
    "test_fact_key.py",
    "test_memory_kind_column.py",
    "test_memory_rule_path_off.py",
    "test_memory_contract.py",
    "test_memory_trace.py",
    "test_memory_s3_grouping.py",
    # 第 1B 批（2026-12-11）：写入近似去重门禁，tmp_path 造库 + 纯 difflib，
    # 3 用例 / 1.3s，不碰 Qt 不联网。
    "test_memory_write_dedupe.py",
    # 第 2A 批：AST 扫描 src，防止绕过 WriteGate 直接写入记忆。
    "test_memory_write_single_owner.py",
    # 第 2B 批：合成模型返回、临时库回填与切换联系人。
    "test_entity_extraction.py",
    # 第 2C 批：摘要回填、情景升级和检索裁剪，模拟 API 和临时数据库。
    "test_memory_lifecycle.py",
    "test_daily_consolidation.py",
    "test_daily_pair_boundaries.py",
    # 第 1C 批（2026-12-11）：三条埋点门禁，纯逻辑 / tmp_path，不建窗口。
    "test_perf_turn_log.py",
    # 知识图谱数据层(2026-10-29): 24 用例 / 1.3s，纯逻辑 + tmp_path 造库，不建窗口。
    # 守的是"图说的和库说的一致"——节点/边数与库内记忆对齐、used_count 只在真用上
    # 时点亮、实体两两共现去重、跨人设边(撞名)单独标 kind、布局确定性与边界钳制、
    # 400 节点上限、坏 entity_tags 不炸。
    "test_knowledge_graph.py",
    # 模拟层批次 2(2026-10-29): 四个文件共 57 用例 / 1.2s，纯标准库 + tmp_path，
    # 不建窗口不联网。守的是"回归库不许自己坏"——标记协议(配对括号/非对象参数/
    # 未知工具/剥离干净)、裁判机械层(五维权重重算/verdict 漂移纠正/台账格式)、
    # 场景矩阵(固定 seed 可复现/人设×面全覆盖/contact 复用)、回归断言(坏数据必红)
    # 与屏蔽表(高危组全拦/安全工具放行/原函数不被调用)。
    "test_sim_tool_markup.py",
    "test_sim_judge.py",
    "test_sim_matrix.py",
    "test_sim_regress.py",
)

# ── 慢档: 建真窗口 / 跑动画 / 拍像素, 单文件 3~80s ─────────────────────────
KNOWN_SLOW = (
    "test_anchor_migration.py",  # 离线 SQLite 快照、跨联系人恢复及实际提示词
    "test_persona_drift_report.py",  # 离线 CLI 子进程
    "test_message_sync.py",  # 两端独立 SQLite 连接和 PyQt6 消息视图
    "test_search_responsiveness.py",  # 真实线程、取消和 SQLite 跨会话检查
    "test_quality_report.py",  # 3G 离线报告，SQLite 快照及跨进程命令行检查
    "test_sticker_scene.py",  # 双端合成图、Qt 输入、SQLite 及模拟 QQ 投递
    "test_memory_feedback.py",
    "test_startup_loading.py",  # 启动阻断、按需模型与跨线程加载
    "test_prompt_persona_voice.py",  # 五位角色实际装配的动作提示
    "test_quality_governance_bounds.py",  # 分范围反馈、限时调整和回退
    "test_repetition_gate.py",  # 复读重试、历史和落账
    "test_reply_pacing.py",  # 桌面和 QQ 的分段与停止
    "test_reply_pipeline.py",  # 普通/流式共享工具、记忆、取消与订阅契约
    "test_request_context.py",  # 四提供商请求边界与取消，异步客户端替身
    "test_reply_requests.py",  # 真实聊天区与桌面请求生命周期
    "test_reply_scope.py",  # 跨 await / GUI 归属，含 Qt 导入
    "test_state_lock.py",  # 真实跨进程争用，不放提交前快档
    "test_qq_card_online_state.py",  # 角色卡 Qt 在线状态

    "test_chat_glass.py",
    "test_chat_history.py",  # 历史分页/滚动锚/原位主题，真实Qt布局与延迟回调
    "test_chat_composer.py",  # A2a 输入确认、草稿和失败重试，真实Qt交互
    "test_input_flow.py",  # A2a 后台提交、取消和图片入口
    "test_input_persistence.py",  # A2a SQLite迁移、锁竞争和提交去重
    "test_desktop_restore.py",  # A2a 精确恢复、导航保存与退出边界
    "test_fonts_bundled.py",     # v2 随包字体: 注册行为要真 Qt QFontDatabase
    "test_chat_theme_switch.py",
    "test_glass_drawer.py",
    "test_pairwise_probe.py",     # probe marker, 默认 skip; 只在 windows 平台真跑
    "test_pet_animation.py",
    "test_smoke_glass.py",
    "test_toast_pet_surfaces.py",
    "test_sim_driver.py",         # 模拟 driver 的邮箱/打桩接口; import scripts/sim, 走全档
    "test_graph_panel.py",        # 关系星图面板: 建 offscreen 顶层窗口 + grab 像素(8 用例 / 1.1s)
    # 情绪面板 v4 定稿门禁(2026-10-31): 同 graph_panel 的形态, offscreen 建 QDialog
    # + grab 像素(11 用例 / <1s)。FAST 已满, 照 test_pet_enabled_flag.py 先例放慢档。
    "test_emotion_panel.py",
    # 记忆星图画布门禁(2026-10-31 D-2): payload/增量锚位/桥时序/档位规格, 全离屏
    # 不建真视图(11 用例 / ~2s) —— 真视图冒烟在 scripts 里跑, 不进门禁。
    "test_graph_canvas.py",
    # 桌宠持久开关(2026-10-29): 5 用例 / 瞬完, 纯配置往返 + 未绑定方法调用。
    # **它本身够快，本该进 FAST**，但 FAST 的文件数上限是 120 且已满 —— 为了
    # 不把门禁拖慢，宁可放慢档；核心的配置往返断言在 test_config.py 里也有一份
    # （那条在快档，能第一时间抓到「存了但读不回来」）。
    "test_pet_enabled_flag.py",
    # 2026-10-30 为了把「情绪→参数接线」的两条新测试放进快档, 腾出两个名额。
    # 挑的是 `--durations` 实测最贵的两只: test_outbox 三处 2.42s / 1.21s /
    # 1.20s(节流与落盘等待), test_tts_switch 三处各 1.00s(起进程探测运行时)。
    # 它们本身**没有毛病**, 只是每条用例都在等 IO, 属"提交流程里最该挪走的"那类;
    # 断言强度一点没降, 只是从"每次提交前跑"改成"慢档跑"。
    "test_outbox.py",
    "test_tts_switch.py",
    # GPT-SoVITS 音色目录(2026-11-26): 假运行时 + 一次 setup 1.1s, 断言全在
    # 纯逻辑层(自定义 catbar 参数、重启后复检、并发切音色的拒绝路径)。
    # **够快本该进 FAST**, 但 FAST 已钉在 125 满额, 依 test_pet_enabled_flag.py
    # 先例放慢档; 真要提它进快档, 先腾一个名额再挪。
    "test_gpt_sovits_voices.py",
    # 主动投递(2026-11-26): 桌面/QQ 双通道、重试与重启、失败落库,
    # 全程假件不建窗口, 17 用例里本文件只占 0.3s —— 同样因 FAST 满额才放这。
    "test_proactive_delivery.py",
    # 通知清理(2026-12-04): 纯 datetime 断言, 不建窗口 —— FAST 满额放慢档。
    "test_notification_cleanup.py",
    # 气泡吞字探针门禁(2026-12-05): offscreen 建 ChatView + grab 像素,
    # 与 test_chat_glass 同形态(4 用例 / ~3s), FAST 满额放慢档。
    "test_probe_bubble_clip.py",
    # 意图路由(2026-12-10): 纯函数 + 工具表断言, 本身够快, 但 FAST 已钉在 130 满额 ——
    # 照 test_proactive_delivery.py 的先例放慢档，不为了加一个文件去抬上限。
    "test_tool_intent.py",
    # 明确请求不能静默(2026-12-10): 纯函数 + 概率分支断言, 本身够快, 但同上 ——
    # FAST 已钉在 130 满额, 照先例放慢档。守的是"她要骰子就得扔": 明确请求
    # 100% 回、话题终结词(嗯/哦/好)仍可静默、信号词表与实现同源。
    "test_should_reply_explicit_request.py",
)

# 快档的耗时上限(秒)。超了说明有人往快档塞了重活, hook 会把提交流程拖慢到
# 让人绕开门禁 —— 那比没有门禁更糟。
FAST_BUDGET_S = 60.0

ENV_READY, ENV_DIRTY = "ready", "not-writable"


def _say(msg=""):
    print(msg, flush=True)


def _discover():
    return sorted(p.name for p in TESTS.glob("test_*.py"))


def _preflight():
    """环境自检。返回 (ok, 问题列表)。

    这里查的三件事都是本仓踩过的坑, 不是仪式:
      · data/ 不可写 → StorageService 的 PRAGMA journal_mode=WAL 直接抛
        sqlite3.OperationalError: unable to open database file, 看起来像代码坏了;
      · logs/ 不可写 → src/utils/logger.py 的 RotatingFileHandler 在 import 期就炸;
      · 没有可用临时目录 → torch 的 dill 导入链在 import 期就抛 FileNotFoundError。
    """
    problems = []
    py = sys.version_info
    if py < (3, 12):
        problems.append(f"Python {py.major}.{py.minor} < 3.12(README 要求 3.12+)")
    for mod in ("pytest", "PyQt6.QtWidgets"):
        try:
            __import__(mod)
        except Exception as e:                       # noqa: BLE001 —— 缺啥就报啥
            problems.append(f"import {mod} 失败: {type(e).__name__}: {e}")
    for sub in ("data", "logs"):
        d = ROOT / sub
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / f".ci_probe_{os.getpid()}"
            probe.write_text("x", encoding="utf-8")
            probe.unlink()
        except Exception as e:                       # noqa: BLE001
            # **不判死**：门禁用例全走 tmp_path，data/ 与 logs/ 只是应用的
            # 运行目录。受限会话（低完整性/只读工作区）里跑门禁是常态，
            # 这里判死会让所有用例被"环境未就绪"挡在门外，而不是真的失败。
            print(f"⚠ {sub}/ 不可写({type(e).__name__}) —— 用例走 tmp_path，"
                  f"门禁继续（仅影响应用运行期日志/数据库）", file=sys.stderr)
    try:
        t = Path(tempfile.gettempdir())
        probe = t / f".ci_probe_{os.getpid()}"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
    except Exception as e:                           # noqa: BLE001
        problems.append(f"临时目录不可用({type(e).__name__}) —— 需设置 TEMP/TMP")
    return (not problems), problems


# 需要额外系统能力才能跑的用例数。受限上下文(低完整性沙箱 / 无开发者模式的
# Windows / 无 SeCreateSymbolicLinkPrivilege 的会话)里这些用例按设计 skip,
# 数量棘轮必须按**本环境实际能力**归一, 否则门禁在这些上下文里永远判红 ——
# 夜间编排会把「环境失败」记成「用例退化」, 进而误判修复无效(2026-10-29 实锤)。
CONDITIONAL_CASES = {
    "symlink": 1,   # tests/test_config_security.py: settings 目录符号链接必须被拒
}


def _capabilities():
    """探测"用例只在特定环境才跑得了"的系统能力。

    只探能力, 不判死: 探不到就记 False, 由棘轮归一化兜底。
    探测本身写临时目录, 失败一律按"没有该能力"处理。
    """
    caps = {"symlink": False}
    try:
        import shutil
        d = Path(tempfile.mkdtemp(prefix=".ci_cap_"))
        try:
            target = d / "t.txt"
            target.write_text("x", encoding="utf-8")
            link = d / "link.txt"
            link.symlink_to(target)
            caps["symlink"] = True
        finally:
            shutil.rmtree(d, ignore_errors=True)
    except Exception:                        # noqa: BLE001 —— 没有能力是正常状态
        pass
    return caps


def _missing_conditional(cond, caps):
    """算出本环境缺的能力一共带走了多少条用例。

    `cond` 来自基线文件(旧基线没有这一节 → 视为 0, 向后兼容);
    `caps` 里没记录的键按"有该能力"处理, 免得新加的能力名把旧环境全判红。
    """
    return sum(int(n) for cap, n in (cond or {}).items() if not caps.get(cap, True))


def _env_for_run():
    env = dict(os.environ)
    # 离屏: 门禁不该弹真窗口。已设则尊重(探针档要 windows)。
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    # 不落 .pyc: 免得 __pycache__ 的 mtime 抖动影响门禁/污染 worktree。
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    # 本仓 cwd 含中文: 强制 UTF-8 输出, 否则 pwsh 下 pytest 的中文全是乱码。
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run_pytest(targets, tier, env):
    cmd = [sys.executable, "-m", "pytest", *targets,
           "-q", "--no-header", "-p", "no:cacheprovider", "--tb=short"]
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout, time.time() - t0


def _tail_summary(out):
    """从 pytest 输出里挑出判定用的那几行。"""
    keys = ("passed", "failed", "error", "skipped", "FAILED", "ERROR", "warnings summary")
    lines = [ln for ln in out.splitlines() if any(k in ln for k in keys)]
    return lines[-12:]


def _counts(out):
    """从最后一行 summary 里抠 passed/failed/skipped 数, 用于棘轮。

    不依赖 pytest 的 JSON 报告(需要插件), 只在 summary 行上做最小解析;
    解析失败返回 None, 让棘轮判成"无法核对"而不是静默放行。
    """
    import re
    last = ""
    for ln in out.splitlines():
        if " passed" in ln or " failed" in ln or " error" in ln:
            last = ln
    if not last:
        return None
    got = {}
    for word in ("passed", "failed", "error", "errors", "skipped"):
        m = re.search(r"(\d+)\s+" + word + r"\b", last)
        if m:
            got[word.rstrip("s") if word == "errors" else word] = int(m.group(1))
    return got or None


def _report_path():
    for d in (ROOT / "logs", Path(tempfile.gettempdir())):
        try:
            d.mkdir(parents=True, exist_ok=True)
            p = d / ".ci_probe"
            p.write_text("x", encoding="utf-8")
            p.unlink()
            return d / "ci-last.json"
        except Exception:                            # noqa: BLE001
            continue
    return None


def _save_report(payload):
    p = _report_path()
    if p is None:
        return None
    try:
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p
    except Exception:                                # noqa: BLE001
        return None


# ── 基线(数量棘轮) ────────────────────────────────────────────────────────
def _load_baseline():
    if not BASELINE.exists():
        return {}
    try:
        return json.loads(BASELINE.read_text(encoding="utf-8"))
    except Exception:                                # noqa: BLE001
        return {}


def _save_baseline(data):
    BASELINE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")


# ── hook 安装 ─────────────────────────────────────────────────────────────
HOOKS = {
    "pre-commit": (
        "#!/bin/sh\n"
        "# 普瑞赛斯 · 提交前门禁(快档, ~15s)。由 python scripts/ci.py --install-hooks 安装。\n"
        "# 绕行: SKIP_CI=1 git commit ...  (只在明确知道自己在做什么时用)\n"
        "[ -n \"$SKIP_CI\" ] && { echo '[ci] SKIP_CI 已设, 跳过提交前门禁'; exit 0; }\n"
        "cd \"$(git rev-parse --show-toplevel)\" || exit 1\n"
        "python scripts/ci.py --tier fast --hook pre-commit || {\n"
        "  echo ''\n"
        "  echo '[ci] 提交被阻断: 快档门禁未通过。修好再提交, 或用 SKIP_CI=1 强行绕过(会留痕)。'\n"
        "  exit 1\n"
        "}\n"
    ),
    "pre-push": (
        "#!/bin/sh\n"
        "# 普瑞赛斯 · 推送前门禁(全档, ~2.5min)。由 python scripts/ci.py --install-hooks 安装。\n"
        "# 绕行: SKIP_CI=1 git push ...\n"
        "[ -n \"$SKIP_CI\" ] && { echo '[ci] SKIP_CI 已设, 跳过推送前门禁'; exit 0; }\n"
        "cd \"$(git rev-parse --show-toplevel)\" || exit 1\n"
        "python scripts/ci.py --tier full --hook pre-push || {\n"
        "  echo ''\n"
        "  echo '[ci] 推送被阻断: 全档门禁未通过。'\n"
        "  exit 1\n"
        "}\n"
    ),
}


def install_hooks():
    """写 .githooks/ 并把 core.hooksPath 指过去。

    **不用 .git/hooks/**: 那里是每台机器各自的, 不入库, 换机就丢; .githooks/ 进仓库,
    谁 clone 谁 --install-hooks 一下就同款。core.hooksPath 是本仓局部配置(.git/config),
    低完整性令牌写不了它 —— 本机必须提权跑。
    """
    d = ROOT / ".githooks"
    d.mkdir(exist_ok=True)
    written = []
    for name, body in HOOKS.items():
        p = d / name
        p.write_text(body, encoding="utf-8", newline="\n")
        written.append(p)

    # 写后自检: 本机 core.autocrlf=true, 一旦 .gitattributes 缺了 `eol=lf` 规则,
    # checkout 出来的 hook 就是 CRLF, sh 读到 "#!/bin/sh^r" 报 bad interpreter,
    # 门禁**静默失效**(提交照过)。这条检查把那种失效变成显式报错。
    bad = [p.name for p in written if b"\r\n" in p.read_bytes()]
    if bad:
        _say(f"❌ {bad} 含 CRLF —— sh 会报 bad interpreter, 门禁会静默失效")
        _say("   确认 .gitattributes 里有 `.githooks/* text eol=lf`")
        return 2
    ga = ROOT / ".gitattributes"
    if not ga.exists() or "eol=lf" not in ga.read_text(encoding="utf-8"):
        _say("⚠️ .gitattributes 缺 eol=lf 规则 —— 别人 clone 后 hook 会变 CRLF 失效")
        _say("   建议加: .githooks/* text eol=lf")

    rc = subprocess.run(["git", "config", "core.hooksPath", ".githooks"],
                        cwd=str(ROOT), capture_output=True, text=True)
    if rc.returncode != 0:
        _say(f"❌ 写 core.hooksPath 失败: {(rc.stderr or rc.stdout).strip()}")
        _say("   本机需要管理员权限(低完整性令牌写不了 .git/config)。")
        return 2
    for p in written:
        _say(f"  写入 {p.relative_to(ROOT)}")
    _say(f"✅ 已把 core.hooksPath 指向 .githooks ({len(written)} 个 hook 生效)")
    return 0


def uninstall_hooks():
    rc = subprocess.run(["git", "config", "--unset", "core.hooksPath"],
                        cwd=str(ROOT), capture_output=True, text=True)
    _say("✅ 已移除 core.hooksPath" if rc.returncode == 0 else "   (本来就没装)")
    return 0


# ── 主流程 ───────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(add_help=True, description="普瑞赛斯测试门禁")
    ap.add_argument("--tier", default="fast", choices=("fast", "full", "probe"),
                    help="fast=提交前 / full=推送前 / probe=配对渲染探针")
    ap.add_argument("--hook", default="", help="由哪个 git hook 触发(仅用于日志)")
    ap.add_argument("--install-hooks", action="store_true")
    ap.add_argument("--uninstall-hooks", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--list", action="store_true", help="列出两档成员")
    ap.add_argument("--no-baseline", action="store_true", help="跳过数量棘轮")
    args = ap.parse_args(argv)

    if args.install_hooks:
        return install_hooks()
    if args.uninstall_hooks:
        return uninstall_hooks()

    discovered = _discover()
    if args.list:
        _say(f"快档 {len(FAST)} 个文件:")
        for n in FAST:
            _say(f"  {n}")
        _say(f"\n慢档 {len(KNOWN_SLOW)} 个文件:")
        for n in KNOWN_SLOW:
            _say(f"  {n}")
        unclassified = [n for n in discovered if n not in FAST and n not in KNOWN_SLOW]
        if unclassified:
            _say(f"\n⚠️ 未归类 {len(unclassified)} 个: {', '.join(unclassified)}")
        return 0

    # 目标选择
    if args.tier == "fast":
        targets = [f"tests/{n}" for n in FAST if n in discovered]
        missing = [n for n in FAST if n not in discovered]
        if missing:
            _say(f"⚠️ 快档里有 {len(missing)} 个文件已不存在: {', '.join(missing)}")
            _say("   请同步 scripts/ci.py 的 FAST 表。")
            return 3
    elif args.tier == "full":
        targets = ["tests/"]
    else:  # probe
        targets = ["tests/test_pairwise_probe.py", "--probe"]

    env = _env_for_run()
    ok, problems = _preflight()
    _say("=" * 68)
    _say(f"普瑞赛斯门禁 · 档位={args.tier}"
         + (f" · 触发={args.hook}" if args.hook else ""))
    _say(f"目标: {len(targets)} 项   Python {sys.version.split()[0]}   "
         f"平台={sys.platform}")
    _say("=" * 68)
    if not ok:
        for p in problems:
            _say(f"❌ {p}")
        _say("\n环境未就绪 —— 这不是用例失败。请在正常用户会话里重跑"
             "(本仓的 data/ 与 logs/ 在受限沙箱下不可写)。")
        _save_report({"when": datetime.now().isoformat(timespec="seconds"),
                      "tier": args.tier, "status": "env-not-ready",
                      "problems": problems})
        return 2

    rc, out, elapsed = _run_pytest(targets, args.tier, env)
    for ln in _tail_summary(out):
        _say(ln)

    counts = _counts(out)
    base = _load_baseline()
    caps = _capabilities()
    ratchet_note = ""

    if counts is None:
        _say("\n⚠️ 没能从输出里解析出用例计数 —— 数量棘轮跳过(不静默放行)。")
    elif not args.no_baseline and args.tier in ("fast", "full"):
        want = (base.get(args.tier) or {}).get("passed")
        got = counts.get("passed", 0)
        cond = (base.get(args.tier) or {}).get("conditional")
        missing = _missing_conditional(cond, caps)
        want_eff = want - missing if want is not None else None
        if missing:
            lack = [c for c in (cond or {}) if not caps.get(c, True)]
            _say(f"\nℹ️ 本环境缺少能力({', '.join(lack)}): {missing} 条用例按设计 skip, "
                 f"有效基线 {want_eff}(原 {want}) —— 这不是用例退化。")
        if want is None:
            ratchet_note = f"基线未建立(本次 passed={got})"
            _say(f"\nℹ️ 基线未建立: 记下 --tier {args.tier} passed={got}, "
                 f"跑 --update-baseline 固化。")
        elif got < want_eff:
            _say(f"\n❌ 数量棘轮: passed={got} < 有效基线 {want_eff} "
                 f"(满能力基线 {want}, 本环境缺 {missing} 条) —— 有用例被删/被跳过。"
                 f"若是有意精简, 跑 --update-baseline 并说明理由。")
            rc = 1
        elif got > want_eff:
            ratchet_note = (f"passed={got} > 有效基线 {want_eff}"
                            f"(新增用例, 记得 --update-baseline)")
            _say(f"\nℹ️ 新增 {got - want_eff} 个用例, 基线待更新: --update-baseline")
        else:
            ratchet_note = f"passed={got} = 有效基线 {want_eff}"

    if args.tier == "fast" and elapsed > FAST_BUDGET_S:
        _say(f"\n⚠️ 快档耗时 {elapsed:.1f}s 超出预算 {FAST_BUDGET_S:.0f}s —— "
             f"hook 会拖慢提交流程, 请把重活挪到慢档。")

    status = "pass" if rc == 0 else "fail"
    mark = "✅" if rc == 0 else "❌"
    _say(f"\n{mark} tier={args.tier} status={status} "
         f"耗时={elapsed:.1f}s 退出码={rc}")
    if ratchet_note and rc == 0:
        _say(f"   {ratchet_note}")

    if rc != 0:
        _say("\n失败明细(尾部):")
        lines = out.strip().splitlines()
        for ln in lines[-40:]:
            _say("  " + ln)
        log = _report_path()
        if log:
            full = log.with_name(f"ci-last-{args.tier}.log")
            try:
                full.write_text(out, encoding="utf-8")
                _say(f"\n完整输出: {full}")
            except Exception:                        # noqa: BLE001
                pass

    _save_report({
        "when": datetime.now().isoformat(timespec="seconds"),
        "tier": args.tier, "hook": args.hook or None, "status": status,
        "exit_code": rc, "elapsed_s": round(elapsed, 1),
        "counts": counts, "targets": len(targets),
        "capabilities": caps,
        "conditional_missing": _missing_conditional(CONDITIONAL_CASES, caps),
    })

    if args.update_baseline and counts is not None:
        if rc != 0:
            _say("⚠️ 本次门禁没通过, **不更新基线** —— 拿失败的计数当基线会把棘轮"
                 "永久设成错误的值。")
        else:
            # 基线记的是"满能力"下的 passed: 缺能力环境里少跑的那几条折算回去,
            # 否则在沙箱里更新一次基线, 满能力环境立刻判"新增用例"。
            missing_now = _missing_conditional(CONDITIONAL_CASES, caps)
            passed_full = counts.get("passed", 0) + missing_now
            base[args.tier] = {"passed": passed_full,
                               "conditional": dict(CONDITIONAL_CASES),
                               "when": datetime.now().isoformat(timespec="seconds")}
            _save_baseline(base)
            _say(f"✅ 基线已更新: {args.tier} passed={passed_full}"
                 + (f"(本环境缺 {missing_now} 条, 已折算)" if missing_now else ""))
    return rc


if __name__ == "__main__":
    sys.exit(main())
