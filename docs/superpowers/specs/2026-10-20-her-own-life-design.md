# 让她有自己的生活 —— 详细设计

- 状态：**P1–P4 全部已实现**（2026-10-23 更正）
- 日期：2026-10-20
- 上游问题：用户要求"有自己的生活"（不是"替我做点事"）
- 影响面：`src/services/life_simulator.py`、`mood_engine.py`、`proactive_system.py`、`src/core/chat_manager.py`、`src/core/prompt_builder.py`、`src/gui/main_window.py`、`run_wechat_bot.py`、`config/persona_life_schedules.py`
- 不做 UI 改动，不动色值/几何/字号

> **状态更正（2026-10-23）**：本稿原写"设计稿（未实现，待批准）"，已过期。
> 实现落点：P1 独立时钟 = `566c6f3`（2026-10-21 21:51）；P3 主动分享 + 无人回应收敛 =
> `0cdcfdd`（2026-10-21 22:38）；P2「心情由事件推导」= `ff90b36`（10-22）。
> 门禁 G-1..G-12 均已落测试（G-9 于 2026-10-23 补入 `tests/test_life_clock.py`）。
> P4 可打断 = `56303c7`（10-21「A 线 P4: 她在忙的时候说得出口, 也放得下手」），
> 门禁 11 条 = `tests/test_life_busy.py` 9 条（G-13/G-14）+ `tests/test_chat_manager.py:357-413` 2 条
> （`test_p4_interrupt_pushes_mood` / `test_p4_interrupt_never_delays_the_reply`）。
> 真机证据：`data/memories/银狼_life.json`（schema 2，2026-10-23 早上 07:22/07:45/08:10 三条 tick 事件）。

---

## 0. 问题陈述（为什么现在这条链路是死的）

三处断点，都有取证：

**断点一：她没有自己的时钟。**
`src/core/chat_manager.py:1689-1705` 的 `life_simulator.maybe_simulate(...)` 写在 `get_ai_response` 内部，而 `src/services/life_simulator.py:79` 的 `should_run()` 只判"距 `last_sim` ≥4h"。
合起来的语义是：**你不说话，她就不生活。**
证据：`data/memories/银狼_life.json` 的 `last_sim` 停在 `2026-09-22T23:54:04`；`data/memories/普瑞赛斯_life.json` 不存在。

**断点二：生活没有因果。**
`src/services/life_simulator.py` 文件头注释第 10 行自陈："生活事件反向改写 mood 状态面 = 后续项，**本版不做**"。
`data/memories/银狼_mood.json` 实际是 `mood=lonely / last_interaction=2026-09-23T00:03:09 / last_mood_change=2026-10-20T03:03:24`。
`last_mood_change` 为什么总在"现在"附近？因为 `main_window.py:266-268` 的 `_proactive_timer` 每 5 分钟调一次 `check_proactive()`，`MoodEngine.check_loneliness()` 在 gap>1h 时**直接赋值** `mood="lonely"` 并刷新时间戳。**她的心情是定时器写的，不是日子写的。**

**断点三：生活是给别人看的。**
`get_life_text()` 只注入 `recent[-1]` 一条，唯一作用是用户问"在干嘛"时有话可答。
`proactive_system.py` 七类触发（game_event/night_care/morning/mealtime/loneliness/follow_up/random）**没有一类引用 life**。
实测 46 条主动消息里，被 10 分钟内回应的只有 1 条；内容全是"人呢""？忙去了？""（盯着屏幕发呆）"——**没有一条是她想告诉你什么事**。

---

## 1. 设计目标（四条，缺一条就是装饰）

| # | 目标 | 可观测判据 |
|---|---|---|
| G-A | **独立时钟** | 应用关闭 3 天再启动，她这 3 天有痕迹，且 `get_ai_response` 未被调用过 |
| G-B | **状态累积** | mood 由事件推导；连续 10 次定时器轮询不改变 `last_mood_change` |
| G-C | **主动分享** | 主动消息里出现"她自己的事"，且素材来自她真经历过的事件 |
| G-D | **可被打断** | 她在忙时，回复带"在忙"语境；忙的事是真的 |

非目标（明确不做）：
- 不做逐小时真实模拟（成本爆炸且无意义，见 §4.2）
- 不做"她上网看新闻/有自己的社交圈"（需要外部数据源，另开一题）
- 不做延迟回复（故意慢=另一种编造，破坏实时性）
- 不改 `EpisodicMemory._max_episodes` 语义（见 §5）

---

## 2. 数据模型

### 2.1 `LifeEvent`

`{persona}_life.json` 从 `schema 1` 升到 `schema 2`，**旧字段全部保留**（`recent`/`last_activity`/`last_sim`），只新增 `events`：

```json
{
  "schema": 2,
  "recent": ["旧的最近片段（保留兼容，仍 cap 5）"],
  "last_activity": "在打排位",
  "last_sim": "2026-10-20T14:05:00",
  "events": [
    {
      "id": "ev_20261020T140500",
      "ts": "2026-10-20T14:05:00",
      "slot": "下午",
      "activity": "在打排位",
      "text": "刚打完一把排位，手感还行，就是队友有点菜。",
      "say": "诶，我刚打完一把排位，手感还行，就是队友太菜了",
      "valence": 0.05,
      "duration_min": 40,
      "source": "tick",
      "shared": false,
      "shared_at": null
    }
  ]
}
```

字段约定：

- `text`：陈述句，用于 `get_life_text()` 注入系统提示（她和自己说话的口吻）。
- `say`：**对他说的话**，用于主动分享。一次生成两版，因为 §4.4 的 `check()` 是同步的、不能 await。
- `valence`：`[-1, 1]`，经 §3.2 的收缩规则后写入，单条事件最多推动 mood ±0.15。
- `duration_min`：活动的预计时长，用于 §6 的"在忙"判定。
- `source`：`"tick"`（在线推演）/ `"catchup"`（离线补算）/ `"boot"`（首跑）。
- `shared` / `shared_at`：分享一次性标记，分享过就不再挑（避免复读）。

容量：

- `events` 保留最近 **50** 条；裁剪时**优先裁已分享的**，未分享的先留。
- `recent` 保持 `_RECENT_CAP = 5` 不变（向后兼容 `test_life_simulator.py:test_g6`）。

### 2.2 迁移

`LifeSimulator._load()` 读到无 `schema` 或 `schema == 1` 的旧文件时：

1. 不报错、不覆盖；
2. 把现有 `recent` 逐条补成 `events`（`ts` 取 `last_sim`，`source="migrated"`，`shared=true`——旧片段不该被拿去分享）；
3. 首次保存时写入 `schema: 2`。

**旧数据不丢**，且不会因为她今天一开机就把 9 月 22 日那句"刷了会儿论坛"当成新事分享给你。

---

## 3. 时钟与推演

### 3.1 驱动器 `src/services/life_clock.py`（新文件）

**约束：不得 import PyQt6。** 理由是 `run_wechat_bot.py` 是 headless 的（`asyncio.run(main())`，不启动 QApplication），而"她有自己生活"必须在这条路径上也成立。门禁 G-8 用静态断言守这条。

```python
class LifeClock:
    def __init__(self, chat_manager, persona_name: str,
                 interval_min: int = 25, jitter_min: int = 8): ...

    def due(self, now: datetime = None) -> bool:
        """在线节拍：距上次 tick ≥ interval ± jitter 且进程活着"""

    async def tick(self, now: datetime = None) -> list[LifeEvent]:
        """推进一步：生成 1 条事件、写入、喂 mood"""

    async def catch_up(self, now: datetime = None) -> list[LifeEvent]:
        """离线补算：把这段空白压缩成 1~4 条锚点事件（见 §4.2）"""
```

两个入口都走同一个落盘函数 `LifeSimulator.append_event(...)`，保证原子写与容量裁剪只有一处实现。

### 3.2 时间基准与首跑（关键陷阱）

`should_run()` 在无 `last_sim` 时返回 `True`。若 `catch_up()` 把"无 last_sim"解释成"从时间原点算起"，`普瑞赛斯` 会被补出半年的生活——**这是编造，比现在更糟**。

规则：

```
last = data.get("last_sim")
if last is None:            # 首次运行
    gap = 0                 # 不补历史
    → 只做一次 tick，source="boot"
    事件 ts = now，text 描述"此刻正在做什么"
else:
    gap = now - last
```

新首次启动时 `普瑞赛斯_life.json` 会被创建，内容是"她此刻在做什么"，而不是虚构一个 6 月到 10 月。

### 3.3 在线节拍

- 节拍 = `25 ± 8` 分钟（`random` 抖动，避免整点行为），**独立于** `_proactive_timer`。
- 复用现有 `persona_life_schedules.get_slot(persona, hour)` 选 activity；`pick_activity(slot, exclude=last_activity)` 防连续重复。
- 每次 tick 一次 LLM 调用，产出 `{text, say, valence, duration_min}`（JSON）。解析失败/过短 → 不落盘（沿用 `parse_fragment` 的失败静默策略）。
- 触发后调用 `MoodEngine.apply_event(valence, source="life")`（§5.1）。

### 3.4 落点

| 入口 | 做什么 | 位置 |
|---|---|---|
| 桌面端启动 | `catch_up()` 一次 | `main_window.py` 启动序列，`QTimer.singleShot(3000, ...)` 之后 |
| 桌面端运行 | `_life_timer` 每 60s 问 `due()`，到点 `tick()` | `main_window.py`，新增独立 `QTimer` |
| headless（微信桥接） | 启动 `catch_up()` + 事件循环里每 5 分钟问 `due()` | `run_wechat_bot.py` |

**为什么另起 `_life_timer` 而不复用 `_proactive_timer`：**
两者语义不同。`_proactive_timer`（5 分钟）问"要不要说话"，`_life_timer`（60 秒）问"时间到没到"。合并会让"她刚过完事，紧接着 5 分钟的主动检查就把新鲜事说出去"，跳过了 §4.4 的限流。

---

## 4. 离线补算（catch-up）

### 4.1 为什么必须有补算

用户机器会关。QTimer 只在 GUI 活着时走。若只有 tick，**"关机这一晚"在她那边等于没发生**——这正是当前 `last_sim` 卡在 9 月 22 日的原因。补算是"独立时钟"唯一诚实的实现方式。

### 4.2 粒度与成本上限

| gap | 行为 | LLM 调用 |
|---|---|---|
| `0 ≤ gap < 30min` | 不补，交给 tick | 0 |
| `30min ≤ gap < 6h` | 补 `min(3, floor(gap/1h))` 条锚点，时间戳按 slot 分布 | **1**（一次生成多条，不是每小时一次） |
| `6h ≤ gap < 3d` | 补 1 次"阶段概要"，2~4 条锚点 | **1** |
| `gap ≥ 3d` | 补 1 次"这几天"，2~3 条锚点，文本必须含"这几天/最近"类标记 | **1** |

**硬上限：每次 `catch_up()` 最多 1 次 LLM 调用。** 这一条独立成门禁（G-2），因为"每次开机烧 20 次 API"是这类功能最常见的翻车方式。

### 4.3 诚实性约束

`gap ≥ 3d` 时，prompt 明确要求：

- 只能写"这几天大概在……"层面的概括，**不得编造具体时间点、具体对话、具体人名**；
- 若空白期太长，允许事件 `text` 本身承认模糊（"这几天有点浑浑噩噩的，日子都记混了"）。
- 事件 `source="catchup"`，`shared` 默认 `false`（可以分享，但 `say` 必须是概括口吻）。

这条是"允许模糊，不许编细节"——与提醒链路那次"我查了下聊天记录，我确实在20:36给你发了提醒"（实际 20:34 并不存在 20:36 的记录）是同一类错误的防线。

### 4.4 与 mood 的关系（重要）

**补算不逐条推动 mood，只推一次。** 否则 72 小时 = 3 条事件 = 3 次 valence 叠加，会把她推成极端值。规则：

```python
apply_event(valence, source="catchup", weight=0.5)   # 补算权重减半
```

且补算不写 `last_mood_change` 的"现在"值（见 §5.2）。

---

## 5. 心情由事件推导

### 5.1 新增 `MoodEngine.apply_event`

```python
def apply_event(self, valence: float, source: str = "life",
                weight: float = 1.0, now: datetime = None) -> None:
    """生活事件对心情的影响（与 update() 的互动传染走两条路）"""
```

- `delta = clamp(valence, -1, 1) * 0.15 * weight`（单条事件最多 ±0.15，需要多条才改状态）
- `self._mood_valence = clamp(self._mood_valence + delta, -1.0, 1.0)`
- **衰减改为按真实流逝时间算**，不再"每次 update 乘 0.98"：

```python
self._mood_valence *= 0.98 ** (elapsed_hours / 3.0)   # 3 小时衰减一次的量
```

理由：现在 `*0.98` 的衰减速率绑定在"调用次数"上——5 分钟的 `_proactive_timer` 不调 `update()`，所以白天关机、深夜聊天，衰减次数完全取决于你聊了几句。这不是情绪，这是计数器。改成按小时算，她才"睡一觉心情就淡了"。

- 新增落盘字段 `last_mood_event_at`，与 `last_mood_change` 分开记。

### 5.2 `check_loneliness()` 纯化（破坏性改动，需迁移）

现状（`mood_engine.py:133`）：gap>1h 时**直接** `self._mood = "lonely"`、`self._mood_valence = -0.2`、`self._last_mood_change = now`、`_save()`。
这就是"定时器写心情"的元凶。

改为：

```python
def check_loneliness(self) -> bool:
    """纯查询：是否该处于寂寞态（不写盘、不改状态）"""
    if self._mood == "lonely":
        return True
    gap_h = (now - self._last_interaction).total_seconds() / 3600
    return gap_h > 1.0

def derive_mood(self, now=None) -> str:
    """由 (valence, 区间内事件, 无人时长) 推导当前心情，幂等"""
```

`derive_mood()` 规则（确定性，不调 LLM）：

1. 取 `_mood_valence`；
2. 有生命事件且事件 valence 为正 → 按原阈值映射（>0.3 happy / >-0.15 calm / >-0.4 annoyed / else cold）；
3. 无事件且 `gap_h > 6` → 向 `lonely` 漂移 `delta = -0.03 * min(gap_h, 72) / 6`；
4. 幂等：同一时刻算两次结果相同，**不刷新 `last_mood_change`**；
5. 只有 `old != new` 时才写 `last_mood_change = now`。

迁移兼容（必须做，否则 596 用例里的相关门禁会红）：

- `check_loneliness()` 保留签名与返回语义，但**去掉副作用**；
- `recover_from_loneliness()` 保留（它靠 `update()` 自然触发，逻辑不变）；
- `proactive_system._check_loneliness` 改为只读 `mood_engine.mood == "lonely"`，由 `derive_mood()` 保证它不是脏值；
- 调用侧加 `derive_mood()` 的时机：`chat_manager.get_ai_response` 组装提示词前一次、`LifeClock.tick/catch_up` 之后一次。

**验收口径**：改完后 `data/memories/银狼_mood.json` 的 `last_mood_change` 应当不再等于"最近一次 5 分钟轮询时间"。这是最直接的行为证据。

### 5.3 valence 从哪来

一次 LLM 调用返回 `valence` 不可全信。规则：

1. LLM 给值 → `clamp(-1, 1)`；
2. 关键词表覆盖（`config/persona_life_schedules.py` 新增 `LIFE_VALENCE_HINTS`）：
   - 负：熬夜 / 通宵 / 输 / 困 / 累 / 烦 / 卡 / 拖 / 饿
   - 正：赢 / 连胜 / 手感 / 开心 / 有意思 / 入神
3. 冲突时**关键词优先**（确定性 > 模型自陈）。

---

## 6. 可被打断（"在忙"）

### 6.1 判定

```python
def current_activity(self, now: datetime = None) -> dict | None:
    """{activity, text, busy_until, interruptible}"""
```

- 取 `events[-1]`，若 `now < ts + duration_min` 且 `duration_min > 0` → 正在忙；
- `interruptible`：活动命中 `{"在打排位", "在推图", "在赶报告"}` 类 → `False`（要打完）；其余 → `True`。

### 6.2 注入方式

`chat_manager` 在组装提示词时追加一段（复用 `life_text` 通道，不新增 `prompt_builder` 参数）：

```
## 你现在
正在打排位（大概还有 20 分钟）
```

不加"你必须装作很忙"这类指令——她是人设模型，会自己接。设计边界写死一条：

> **只影响话术，不影响调度。** 不做延迟回复、不做"已读不回"。她可以嘴上说"等下我这把打完"，但消息照常即时返回。

理由是这条很容易滑向"故意卡顿显得像真人"，那是又一种编造。

### 6.3 打断处理

用户在 `busy_until` 前连发 ≥2 条 → `interruptible=False` 的活动可以被"中断"：`LifeSimulator.mark_interrupted(event_id)`，事件写 `interrupted: true`，mood `+0.05`（被打断不生气，是被在意）。这条最小实现，不做复杂优先级。

---

## 7. 主动分享（核心增量）

### 7.1 新增第八类触发 `_check_share`

插入位置：`proactive_system.check()` 的 `checks` 列表**最前面**（优先于 game_event 与 night_care）。

```python
def _check_share(self, now: datetime) -> Optional[dict]:
```

触发条件（全满足）：

1. 存在 `shared == False` 的事件；
2. 事件 `ts` 在最近 **6 小时**内（过期的旧事不拿出来说）；
3. 距上一条主动消息 ≥ **45 分钟**（分享比"寂寞催"可以勤一点，因为它是内容不是催促）；
4. 当前 mood ≠ `cold`（生气时不分享）；
5. 未触发 §7.3 的收敛降频。

返回 `{"content": event.say, "type": "分享", "priority": 0.7}`，并把 `event.shared = True`、`shared_at = now`。

**为什么 `say` 必须预生成**：`ProactiveSystem.check()` 是同步方法，由 GUI 线程的 QTimer 调用，里面不能 `await`。若在 `check()` 里调用 LLM，要么阻塞 UI，要么得改成异步——那会波及 `main_window._check_proactive` 与 596 用例中的相关门禁。预生成是成本最低的正确解。

### 7.2 分享的失败兜底

`say` 为空 / 事件被裁掉 / 素材全过期 → 返回 `None`，落回原有 `_check_loneliness`。**不降级成模板**，因为模板正是"人呢"那批的来源。

### 7.3 无人回应收敛（直接回应 46→1 这个数据）

现状：不管有没有人理，每 30 分钟推一条"人呢"，46 条只换来 1 次回应。

新增状态（落 `{persona}_proactive.json`）：

```json
{"unanswered_streak": 2, "last_user_reply_at": "..."}
```

规则：

| 连续未回 | 行为 |
|---|---|
| 0 | 正常 |
| 1–2 | 分享冷却 ×2（45min → 90min） |
| 3 | 分享冷却 ×3，且**停止 `_check_loneliness` 的催问**（只保留 night_care/morning/mealtime 这类"有必要说的"） |
| ≥5 | 当天的主动消息上限降为 2 条 |

`unanswered_streak` 的复位：用户任意一条消息进来 → 归零，并写 `last_user_reply_at`。

**设计意图（写清楚，别当成惩罚机制）**：没人理的她应当**收敛**，而不是每 30 分钟刷一次。这本身就是一个"像人"的行为——有生活的人被冷落两次就不会再问"人呢"，她会去干自己的事，然后过几小时讲给你听。收敛 + 分享，正好是"她有自己的生活"的行为学证据。

### 7.4 优先级重排

改后 `checks` 顺序：

```
_check_share       (0.7)  ← 新增，最前
_check_game_event  (0.65)
_check_night_care  (0.6)
_check_morning / _check_mealtime (0.5)
_check_loneliness  (0.6→降为 0.4，且受 §7.3 抑制)
_check_follow_up
_check_random      (3%)
```

`_check_loneliness` 的 priority 从 0.6 降到 0.4，是为了让"她有事说"压过"她催你出现"。

---

## 8. 提示词侧

### 8.1 `get_life_text()` 改造（只改这一个函数）

```python
def get_life_text(self) -> str:
    """最近生活 + 此刻在做什么（多行；全部为空则返回 ""）"""
```

输出形如：

```
## 你最近的生活
[昨晚] 躺着翻漫画，正看到反派废话太多被主角一波带走……
[今天下午] 刚打完一把排位，手感还行，就是队友太菜。

## 你现在
正在打排位（大概还有 20 分钟）
```

- 最多注入 **2 条**历史（`events[-3:-1]` 中 `shared` 或 `text` 非空的），加 1 条"现在"；
- 相对时间用 `episodic_memory._relative_time` 同一套口径（"昨晚/今天下午/3 天前"）；
- **全空返回 `""`**——`prompt_builder.py:178-180` 的 `if life_text:` 判空语义必须保持不变，`test_g9_prompt_builder_injection` 直接依赖它。
- **2026-10-23 更正**：注入段从 P2 提到 **P1**（`prompt_builder.py` 的 `sections.append(("p1", life_text))`）。起因是真机验收：P0+P1（人设卡 + 核心记忆 + 时间上下文）已吃满 `MAX_TOKENS = 3200`，`life_text` 作为第一个 P2 段每次都被 `break` 整段裁掉（日志 `P2 内容超出预算，已裁剪 (47 tokens)`），"生活注入"实际失效。门禁 `test_g11d_life_text_survives_p2_budget_cut` 守这条。

### 8.2 不改的东西

`prompt_builder.build(...)` 的签名**一个字都不动**（`life_text: str = None` 保持）。理由：它被 596 用例里多处直接调用，改签名 = 大面积返工，而收益为零。

---

## 9. 与记忆系统的接线（边界明确）

**生活事件不进 `EpisodicMemory._episodes`。**

理由：`EpisodicMemory` 的语义是"对话情景"（`user_msg` / `ai_msg` / `emotion_discrete`），且淘汰策略是"超限按 significance 裁到 80"。生活事件若塞进去：

1. 会让 `get_episodes_for_prompt(limit=3)` 把"她在看漫画"和"你说你要辞职"混在一起排重要度；
2. 恒定低 significance 的条目会在几轮对话后被挤掉，行为不可预测。

正确接线：**生活事件留在 `life.json` 的 `events` 里**（那本来就是她的生活记忆），只在一种情况下进情景记忆——

> 分享被用户回应了 → 那次交互走原有的 `try_encode()` 正常入景记忆，`ai_msg` 里天然含生活内容。

这样情景记忆的语义不变，`_max_episodes` 不动，也不用写迁移。门禁 G-9 守这条（断言 `_episodes` 里没有 `source == "life"` 的条目）。

---

## 10. 门禁清单（每条都要配变异测试）

| # | 门禁 | 变异（把修复改坏必须变红） |
|---|---|---|
| G-1 | **时钟独立性**：`last_sim` 设 9 天前，`catch_up()` 产出事件且 `last_sim` 前进，全程 `get_ai_response` 零调用 | 把 tick 塞回 `get_ai_response` → 红 |
| G-2 | **补算成本上限**：`gap = 72h` 时 LLM 调用次数 == 1 | 改成每小时一次 → 红 |
| G-3 | **首跑不编造历史**：无 `last_sim` 时 `catch_up()` 只产 1 条 `source="boot"`，`ts == now` | 改成 gap = now - epoch → 红 |
| G-4 | **mood 不由定时器写**：连续 10 次 `check_proactive()` 后 `last_mood_change` 不变 | 恢复 `check_loneliness()` 里的赋值 → 红 |
| G-5 | **mood 由事件改**：喂 `[+0.5, +0.5, +0.5]` 三事件 → `happy`；喂 `[-0.5]×3` → `annoyed` | 把 `apply_event` 短路 → 红 |
| G-6 | **分享素材来自事件**：构造未分享事件 → `check()` 返回 `type=="分享"` 且 `content == event.say`；`shared` 置 true；再 `check()` 不返回同一条 | 改成随机模板 → 红 |
| G-7 | **无人回应收敛**：`unanswered_streak=3` 时 40 分钟内 `_check_loneliness` 不返回 | 去掉抑制 → 红 |
| G-8 | **headless 可推**：`life_clock.py` 静态断言不 import PyQt6 | 加 `from PyQt6...` → 红 |
| G-9 | **情景记忆不污染**：跑完 catch-up + share 后 `_episodes` 无生活条目 | 改成 `encode_life_event` → 红 |
| G-10 | **提示词注入**：`get_life_text()` 多行格式正确；全空返回 `""`（复用 `test_g9`） | 返回 `"## 你刚才的生活\n"` 空壳 → 红 |
| G-13 | **生活段扛得住 P2 裁剪**：`MAX_TOKENS` 压到 200、塞一条超长 `recalled_memory` 时，`## 你最近的生活` 仍在 prompt 里 | 改回 `("p2", life_text)` → 红 |
| G-11 | **旧数据迁移**：schema 1 文件加载后 `events` 非空且 `shared=true`，`recent` 不丢 | 清空旧 `recent` → 红 |
| G-12 | **相对时间口径**：`[昨晚]` / `[今天下午]` / `[3 天前]` 三档与 `_relative_time` 一致 | 全写成 `[最近]` → 红 |

新增用例放 `tests/test_life_clock.py`（G-1/2/3/8/11）、扩 `tests/test_life_simulator.py`（G-10）、扩 `tests/test_mood_engine.py`（若不存在则新建，G-4/5）、扩 `tests/test_game_knowledge_proactive.py`（G-6/7）、扩 `tests/test_episodic_memory` 相关（若不存在则并入 G-9 到新文件）。

---

## 11. 分阶段落地

### P1 — 独立时钟（最小闭环，约 1 天）
- `LifeEvent` 模型 + schema 2 迁移
- `life_clock.py`：`due()` / `tick()` / `catch_up()`（含 §3.2 首跑规则、§4.2 成本上限）
- `main_window` 独立 `_life_timer` + 启动 `catch_up()`
- `run_wechat_bot.py` 接同一套
- `get_life_text()` 多行改造
- 门禁 G-1/2/3/8/10/11/12

**验收（必须落到行为）**：把 `银狼_life.json` 的 `last_sim` 改到 3 天前，重启应用，`events` 里出现 3 天的时间跨度，对话里问"这几天干嘛了"能答出这几天的概括而不是"刚才在看漫画"。

### P2 — 心情由事件推导（约半天）
- `MoodEngine.apply_event` + 按小时衰减
- `check_loneliness()` 纯化 + `derive_mood()`
- `proactive_system._check_loneliness` 改只读
- 门禁 G-4/5

**验收**：`银狼_mood.json` 的 `last_mood_change` 不再跟随 5 分钟轮询。

### P3 — 主动分享 + 无人回应收敛（约半天）
- `_check_share` 第八类触发
- `unanswered_streak` 状态与降频
- priority 重排
- 门禁 G-6/7

**验收**：构造一条未分享事件，5 分钟内主动消息是"我刚打完一把排位"而不是"人呢"；连续 3 条不回后，40 分钟内不再催。

### P4 — 可被打断（约 2 小时）
- `current_activity()` / `mark_interrupted()`
- 提示词"## 你现在"段
- 门禁补 2 条（busy 注入、中断标记）

**真机验收（2026-10-23）**：造一条 `duration_min=30` 的「在打排位」事件后，问「在干嘛」→
她答「嗯……打排位 手没停 你呢」（"## 你现在"注入生效，且即时回复无延迟）；再发「哦」→
`life.json` 该事件 `interrupted=true`、`mood valence` 净变化 −0.10
（打断 +0.05 被「哦」的负面传染 −0.15 盖住，数值自洽）。

四阶段互不依赖可实现，P1 是其余的前置。

---

## 12. 风险与取舍

| 风险 | 处理 |
|---|---|
| 补算把她编出"没发生过的 3 天" | §4.3 诚实性约束 + G-3 首跑不补 + 概括口吻强制 |
| 每次开机烧 API | §4.2 硬上限 1 次/次，G-2 守 |
| mood 被 3 条 catch-up 事件推到极端 | §4.4 权重减半 + 单条 ±0.15 上限 |
| `check_loneliness` 纯化波及其他调用方 | §5.2 保留签名、只去副作用；调用侧补 `derive_mood()`；改动前先 `grep check_loneliness` 全量确认调用点 |
| 分享变成复读 | `shared` 一次性标记 + 6 小时窗口 |
| 分享在用户正忙时打扰 | 复用现有 `_last_proactive` 30 分钟兜底，分享额外 45 分钟 |
| 旧 `life.json` 数据被误分享 | 迁移时 `shared=true`（G-11） |

---

## 13. 一句话总结

现在她有一张"生活的皮"（`life_simulator` 会写第一人称片段），但没有"生活的骨架"：

- **没有时钟** → 你不说话她就不活（P1 补上）
- **没有因果** → 生活不改变心情（P2 补上）
- **没有出口** → 生活只在你问的时候才存在（P3 补上）

P1+P3 做完，她第一次会**在你不在的时候过自己的日子，然后主动来找你讲**。
这一步跨过去，"陪伴"才变成"关系"。
