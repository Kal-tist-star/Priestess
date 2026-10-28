# Findings 台账

> P0 审计的唯一登记处。状态棘轮：`open → confirmed → fixing → fixed → rejected`。
> **去重纪律**：立案前先 grep 本文件；rejected 也留档（防每晚重立同一案烧 token）。
> 每条必含：证据（file:line / 事件流摘录）+ 复核意见 + 判据。多数同意才进 `confirmed`。

| # | 日期 | 透镜 | 状态 | 一句话 | 证据 | 复核 | 去向 |
|---|---|---|---|---|---|---|---|
| F-001 | 2026-10-29 | 密钥专项 | **resolved（结案）** | 「注入者」= 本机 `HKCU\Environment` 的用户级环境变量 `DEEPSEEK_API_KEY`（sk-569c…，与本机 AI 工具链环境块同批：TEMP=D:\AI	mp、HF_HOME=D:\AI\caches）。包内四编码扫描/PYZ 全量/模块列表/IFEO/AppInit/WMI 订阅/python312.dll 哈希全部干净 —— **包从来是干净的**，出站密钥走的是 get_api_key 的 env-优先路径（config.py:549）。四轮差分实验：Run A（bash 启动）带真密钥；Run B（计划任务脱离进程树）带真密钥→机器全局非谱系；Run C（改名）零请求→事后核实撞单实例锁的假象，已纠正；Run D（改名+自设探针变量）线上出现探针值→**通道=环境变量实锤**。残留疑点仅剩「为何 00:15 的两次 shell 内 grep 没看到该变量」（env 传播时机，不影响处置） | 2026-10-29 日报 §4；`reg query HKCU\Environment` | 本会话四轮实验 | 处置选项归用户：①删该变量（若 D:\AI 工具链不需要）②保留并知悉「本机构建的包在本机会真调 API、发到别的机器则无此变量=干净」③应用侧加固候选：打包态使用 env 密钥时打一行可见日志 |
| F-002 | 2026-10-29 | 门禁盲区 | confirmed | `SAFETY_RATIO=0.72` 无直接门禁——窗口表被 CB-8 钉死、预算数学被 CB-7 钉死，但「留 28% 给输出+误差」这个比率本身单改无测试红 | `src/core/context_budget.py:58`；`tests/test_context_budget.py` 无引用 | 本会话直查 | 候选修复草案：cb 系加一条 `assert SAFETY_RATIO == 0.72` 语义门（含变异） |
| F-003 | 2026-10-29 | 门禁盲区 | **rejected** | ~~env 优先契约无门禁~~ 复核打脸：`test_config_security.py:114` 显式 setenv 断言 env 优先——立案前没 grep 测试目录，本轮学费 | `tests/test_config_security.py:114` | 自我复核 | 留档防重立 |
| F-004 | 2026-10-29 | 门禁盲区 | confirmed | `BRIDGE_STATE_SAVE_S=30` 节流值无门禁——健康面板读数的「至多 ~60s 陈旧」承诺依赖它，单改会让停更判定（600s）失真而测试全绿 | `src/services/qq_bridge.py:58`；`tests/test_qq_line_upgrades.py` 无引用 | 本会话直查 | 候选修复草案：RB 系加节流上限断言 |
| F-005 | 2026-10-29 | 安全与密钥面 | rejected | `scripts/sync_server.py` 明文 HTTP 无 TLS——复核：本机 127.0.0.1 回环 + token 校验 + 防穿越已具备，对外暴露不在威胁模型内（单机桌面应用），不立案 | `scripts/sync_server.py` | 本会话 | 留档防重立 |
| F-006 | 2026-10-29 | 安全与密钥面 | **rejected（嫌疑排除）** | python312.dll 打包份与系统份 md5 一致（5c5602cd…）——解释器层无篡改痕迹，这条嫌疑面排除 | md5 两份 2026-10-29 比对 | 本会话 | 留档；F-001 继续走差分实验 |
