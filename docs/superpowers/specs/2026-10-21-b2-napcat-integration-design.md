# B2 · NapCat 接入 + L0 审核（设计稿，未实现，待批准）

> 上游：`2026-10-20-b1-relationship-model-design.md`（B1 关系模型，已实现 P0–P4）
> 日期：2026-10-21
> 状态：设计稿。**本文件只描述 B2，不含 B3/B4。**

---

## 0. 目标与非目标

### 0.1 一句话

让银狼在她自己的 QQ 号上**收到真人的消息、认出谁是谁、把回复发出去**，且在 L0 阶段**每一条外发消息都必须经过主人的手**。

### 0.2 为什么是现在

B1 把"她认得出谁是谁"做完了：`contacts` 表、记忆按 `owner_id` 分区、`source_trust` 分层、`inbox` + `WriteGate` 单写者、`owner_facts` 隐私硬边界。这些能力**现在没有任何调用点**——`write_gate.py` 与 `avatar_gate.py` 还是 `test_smoke_glass.py` 里的临时登记。

B2 就是把它们接到真实输入上。

### 0.3 非目标

- **不做 B3 的白名单自动回复**（L1）。B2 只有 L0：人工审核后发送。
- **不做群聊主动发言调度**。群消息 B2 只收、只入库、只在被 @ 且审核通过时回复。
- **不做 L2 全自动**。
- **不实现"她的时钟"**（A 线设计已交付未实现，见 `2026-10-20-her-own-life-design.md`）。
- **不碰登录凭据**。NapCat 自己维护 NTQQ 登录态（扫码），本程序不存 QQ 密码、不存 token。

---

## 1. 架构与进程模型

```
NTQQ 客户端（腾讯官方，用户手动登录）
   └── NapCat（注入式插件，独立进程，OneBot 11 协议）
          │  反向 WebSocket（NapCat 主动连我们，127.0.0.1:6700）
          ▼
普瑞赛斯桌面端（同一个 Python 进程，已有 ChatManager / StorageService）
   ├── qq_bridge.py        连接、心跳、重连、事件分发
   ├── inbox（已有表）      所有入站先落库
   ├── write_gate.py（已有）唯一写者，消费 inbox
   ├── outbox（新表）       所有出站先落库，等审核
   ├── 审核面板（GUI）      主人点"发"
   └── sticker_sync.py（新）QQ 收藏表情双向同步
```

### 1.1 为什么是"反向 WebSocket"

三个选项里选它：

| 方案 | 程序角色 | 问题 |
|---|---|---|
| NapCat 正向 WS（我们连它） | 客户端 | 我们自己要处理重连退避，且端口暴露方向不好控 |
| **NapCat 反向 WS（它连我们）** | **服务端** | **只监听 127.0.0.1；重连由 NapCat 负责；天然拒绝外部连接** |
| HTTP 回调 | 服务端 + 轮询 | 事件要回推，多一套接口 |

反向 WS 同时承载事件（入站）与 action（出站），一条连接搞定。**token 必填**，即使只监听本机——同机其它程序也能连 127.0.0.1。

### 1.2 单写者不变

QQ 事件**不直接**调 `ChatManager`。路径固定为：

```
NapCat event
  → qq_bridge 转成统一 dict
  → write_gate.submit("incoming_msg", contact_id, payload)   # 只 INSERT
  → write_gate.drain()                                       # 唯一写者
     → chat_manager.add_user_message(..., contact_id=...)
```

理由与 B1 §2.6 一致：并发变排队、断线可对账、可审计。B2 **不新开写者**。

### 1.3 与桌面端共存

同一个 `ChatManager` 实例、同一个 `data/chats.db`。区别只在 `switch_persona(persona, contact_id=...)` 的第二个参数。

**关键**：QQ 消息进来时**不切**桌面端正在看的会话。做法是 `qq_bridge` 用一个**独立的 ChatManager 视图**——不是新实例，而是显式传 `contact_id` 的调用路径（B1 已把 `add_user_message` / `get_ai_response` 的 `contact_id` 打通）。若发现必须切全局 `current_session`，说明 B1 的分层有漏，优先补 B1 而不是在 B2 里绕。

---

## 2. 配置

`config/settings.json` 新增（该文件已在 `.gitignore`，不会进仓库）：

```json
{
  "qq_bridge": {
    "enabled": false,
    "listen_host": "127.0.0.1",
    "listen_port": 6700,
    "token": "改成随机串",
    "persona": "银狼",
    "self_uin": "她的QQ号",
    "owner_uin": "你的QQ号",
    "mode": "L0",
    "max_out_per_10min": 6,
    "typing_delay_ms_per_char": 45,
    "typing_delay_max_ms": 3000
  }
}
```

- `enabled` 默认 **false**。B2 全部功能挂在它后面，关掉时程序行为与今天逐字节相同（门禁 G-31）。
- `owner_uin` 是**唯一**能让 `trust_tier=0` 的号。**不能从消息内容推断**，只能来自配置（B1 §4 已定：来源分层不可逆）。
- `mode` 只允许 `"L0"`，写别的直接启动失败并报错（防止有人手改成 L2 就以为全自动了）。

---

## 3. 入站

### 3.1 事件白名单

只处理四类，其余丢弃并记 debug 日志：

| NapCat 事件 | 用途 |
|---|---|
| `message.private` | 私聊消息 |
| `message.group` | 群消息（B2 只入库，只有被 @ 才进审核队列） |
| `notice.group_increase` | 有人加群（进 contacts 建议名单） |
| `meta_event.lifecycle` / `heartbeat` | 连接存活 |

### 3.2 归属映射

| 来源 | `contact_id` | `sender_id` | `trust_tier` |
|---|---|---|---|
| 私聊，来自 `owner_uin` | `owner:<persona>` | 同左 | 0 |
| 私聊，其他人 | `qq:<uin>` | 同左 | 2（不认识）/ 1（白名单，B3 起） |
| 群聊 | `qq:group:<group_id>` | `qq:<sender_uin>` | 取 **sender 的** tier，不取群的 |

群聊的 `contact_id` 是群、`sender_id` 是人——这是 B1 §2.3 定下的分离，B2 是它第一次真正被用到。

### 3.3 幂等

`inbox` 加一列 `dedup_key TEXT`，并建部分唯一索引：

```sql
ALTER TABLE inbox ADD COLUMN dedup_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_inbox_dedup
  ON inbox (dedup_key) WHERE dedup_key IS NOT NULL;
```

`dedup_key` = `f"qq:{message_id}"`。NapCat 重连后可能重投最近事件，没有这个键就会重复入库、重复回复。**这是 B2 最容易漏的一条**——重连发生在半夜，症状是"她怎么把同一句话说了三遍"。

### 3.4 图片与表情

- 图片：`get_image` 取到本地临时文件 → `vision_service.describe_image_base64()` → 描述写入 `messages.metadata.vision_desc`（B1 §9 已定，避免 `[系统: ...]` 被当成主人原话进记忆）。
- 表情（`mface` / 图片形式的梗图）：先 `describe_image_base64` 判"是不是表情包"；**只有判出来才可能触发回图**（B1 §8.3 已定的 `got_image` 路径）。看不懂就当没看见，不做情绪推断。

---

## 4. 出站

### 4.1 一条消息的完整路程

```
get_ai_response() 产出文本
  → sticker/文本分段
  → scrub_outgoing(text, contact, owner_facts)      # B1 §4.2，必经
  → outbox.submit(...)                              # 状态 pending
  → 【L0】主人在审核面板点"发"
  → 节流闸门（同一联系人 10 分钟内 ≤ max_out_per_10min）
  → 打字延迟（len(text) * 45ms，上限 3s）+ 随机抖动
  → NapCat send_private_msg / send_group_msg
  → outbox 更新 sent / failed
```

**`scrub_outgoing` 不能省，也不能只在某些路径上调**。它是"她不会说出你住哪"的最后一道闸。门禁 G-28 的变异方式就是把它注释掉，然后断言手机号用例必红。

### 4.2 消息段选择

| 内容 | 消息段 | 备注 |
|---|---|---|
| 普通文本 | `text` | 长文按句拆 1–3 条，不整段轰过去 |
| 表情包（她的收藏） | `image`（`file://` 本地路径） | **实测唯一可行形态**，见下方勘误 |
| 图片 | `image` | 她换头像用的候选图等 |
| 语音 | `record` | NapCat 内置 ffmpeg 转 silk；B4 已开放（见 §12 注记），发 `{"type": "record", "data": {"file": "file:///<绝对路径>"}}` |

> **2026-10-22 勘误（真机实测，推翻了本节原来的 `mface` 方案）**：
> `fetch_custom_face_detail` 返回的是**个人收藏表情**（`personal_emoji`），
> 20 个字段里没有 `package_id` / `key`；实测项形状为
> `{uin, emoId, emoPath, isExist, isThumbExist, resId, url, md5,
> emoOriginalPath, thumbPath, RomaingType, isAPNG, isMarkFace, eId, epId,
> ocrWord, modifyWord, exposeNum, clickNum, desc}`。硬拼一个 `mface` 段发出去，
> NTQQ 内核直接拒：`retcode 1200`、`EventChecker Failed`、
> `EventRet.result = -13100`；**同一条消息里的 `image` 段正常送达**
> （`retcode 0`，`message_id` 有值）。所以出站一律走 `image`，
> 不存在"原生优先、拼不出才降级"——那两档在真机上只有一档。
> 门禁 G-26 随之改写为「表情行发成 `image`、绝不发 `mface`」。

`add_custom_face` 的返回值同样不可依赖：实测只有
`{"result":0,"errMsg":"","isExist":0}`，**不含 `resId`**。所以推送后先记
`md5:<hex>` 占位键，再由下一次 `fetch` 按 md5 认领成真 `resId`；
占位键永远不送去 `set_custom_face_desc` / `delete_custom_face`（拿假键操作
收藏夹等于盲删）。`set_custom_face_desc` 另有三个实测约束：`md5` **必填**、
`emoji_id` **不参与定位**（`emoId`/`epId`/`eId`/`resId`/空串都成功）、
`res_id` 必须是真的。

### 4.3 人类节奏

三条硬约束，都不是为了像人是**为了避免不像人**：

1. **不秒回**：延迟下限 1.2s。真人看到一个短句也要 1 秒以上。
2. **按字符数算延迟**：`len(text) * 45ms`，上限 3s。长回复多打一会儿。
3. **不连发超过 2 条**：三条以上的短消息是机器人的特征（"在吗""在的""怎么了"）。超过就合并成一条。

**反例写清楚**：不要为了"像人"做已读不回、故意卡顿、随机不回复——那是不可控的不可靠，和 B1 §7.3 的"无人回应收敛"是两回事。

### 4.4 审核面板（L0）

GUI 新增一个侧栏（不动主界面布局）：

- 列表：待发消息（联系人、原文、命中的隐私替换项、生成耗时）
- 三个按钮：**发送** / **改写后发送** / **丢弃**
- 每行显示 `scrub_outgoing` 的 hits（若有），让主人一眼看到"这句差点说了什么"
- **默认不显示历史已发送内容**，只看待发

L0 的验收标准很硬：**没有任何一条消息能在没有 `approved_by` 的情况下进 NapCat**。门禁 G-23 直接连一个假的 NapCat 端点，断言未审核的消息零调用。

---

## 5. 表情包：图库 = 本地目录 + 她的 QQ 收藏

> 本节是 2026-10-21 追加，前置结论见下。

### 5.1 为什么不用"QQ 输入框搜索表情包"

NapCat 没有搜索接口（扩展动作里关于表情的只有 `ocr_image` / `fetch_custom_face` / `fetch_emoji_like` / `get_emoji_likes`）。那个搜索是客户端 UI + 腾讯内部接口，需要登录态。要做只能 UI 自动化（UIAutomation / AutoJs6），QQ 一更新就废，且**搜索结果无法预审**。

### 5.2 改用收藏表情：读写都齐

`packages/napcat-onebot/action/extends/CustomFace.ts`（底层 `this.core.apis.MsgApi`）：

| action | 底层方法 | 能力 |
|---|---|---|
| `fetch_custom_face_detail` | `fetchFavEmojiList(count)` | 读收藏列表（实测字段：`resId` / `md5` / `emoId` / `epId` / `desc` / `url` 等 20 个，**没有 `packageId`**） |
| `add_custom_face` | `addFavEmoji({...})` | **本地图片 → 她的收藏表情**（`is_mark_face=false, is_origin=true`）；返回 `{result, errMsg, isExist}`，**不含 resId** |
| `set_custom_face_desc` | `modifyFavEmojiDesc(...)` | **写描述，QQ 客户端可见**；`md5` 必填、`emoji_id` 不参与定位 |
| `delete_custom_face` | `deleteFavEmoji(ids)` | 删除（需先取 `resId`，md5 不能直删；`res_id` 收单个字符串或列表都可以） |

这条链把"图从哪来"彻底解开：ChineseBQB / 聊天记录导出 / ComfyUI 现生成，都能进她的收藏。

### 5.3 双写与台账

新建 `src/services/sticker_sync.py`：

```python
class StickerSync:
    def pull(self) -> dict          # fetch_custom_face_detail → 与 ledger 对账
    def push(self, tag: str) -> dict  # add_custom_face + set_custom_face_desc
    def prune(self, now=None) -> dict # 按 expires_at 删公共梗
```

台账落 `data/memories/{persona}_qq_faces.json`：

```json
{
  "schema_version": 1,
  "synced_at": "2026-10-21T03:00:00",
  "faces": {
    "<resId 或 md5:&lt;hex&gt; 占位键>": {
      "tag": "smug",
      "md5": "…",
      "emoji_id": "0",
      "desc": "得意，嘴角上扬",
      "source": "assets|qq",
      "added_at": "2026-10-21T03:00:00",
      "expires_at": null,
      "placeholder": false
    }
  }
}
```

键的两态是实测逼出来的：`add_custom_face` 不回 `resId`，所以刚推上去的项
先用 `md5:<hex>` 占位（`placeholder: true`），下一次 `pull()` 按 md5 换成真
`resId`。`package_id`/`key` 字段**已删** —— 个人收藏表情里根本没有它们。

`source != "assets"` 的条目必须有 `expires_at`（人设图永久，公共梗有寿命）。
`source == "qq"` 表示"她在 QQ 收藏里本来就有的"，程序不猜它的 tag（留空），
标注是人的活。

### 5.4 寿命与容量

- **公共梗 45 天**，人设图不过期。理由：半年后还在发去年的梗，比不发更露馅。
- 收藏有数量上限（具体值未验证）。`pull()` 读回真实数量，超过 `FACE_SOFT_CAP = 180` 时 `prune()` 先删"最老的、已过期的、来源是公共图库的"，**永不删 `source == "assets"`**。
- 删除失败不阻断流程，记 warn 并把该条标 `orphan`（可能已被主人手动删掉）。

### 5.5 半自动补货

"她自己搜表情包"这个行为是合理的，但程序不能搜。折中：

```
她想要新表情 → outbox 写一条 kind="face_request"（描述："想要一张翻白眼的表情"）
   → 审核面板出现"表情需求"一栏
   → 主人（或半自动）在 QQ 里搜一次、收藏几个
   → 程序 fetch_custom_face_detail 读回 → 标注 → 入 ledger
```

不可编程的那半段留在人工侧，可编程的全部交给程序。每次人工操作只有几秒。

### 5.6 与既有 P4 的关系

P4 已经做完：三件套标注、`should_offer_sticker` 时机、频控、`understand_sticker`。B2 只改**载体**：

- 候选池从 `assets/stickers/{persona}/` 扩到"本地目录 ∪ ledger 里未过期的收藏"
- 发送从"返回 tag 让 GUI 画图"变成"返回 tag → 拆成独立的 `image` 行"（原计划的
  `mface` 段已被 2026-10-22 真机实测推翻，见 §4.2 勘误）
- `stickers.json` 的 `emotion/description/recommendation` 复用为 `set_custom_face_desc` 的文本源

**不改** `should_offer_sticker` 的判据（P4 已定，改它等于改人设频率）。

---

## 6. 自我形象落到 QQ

B1 P3 已有 `{persona}_self.json`（`identity` 硬约束 / `aesthetic` 软约束 / `avatar_history` / `longnick_history`）。B2 只做同步：

| 本地字段 | NapCat action | 频率约束 |
|---|---|---|
| `avatar.current` | `set_qq_avatar` | 7 天（B1 `AVATAR_MIN_INTERVAL_DAYS`） |
| `longnick` | `set_long_nick` | 同一理由不缺省 |
| `status.kind` | `set_online_status` / `set_diy_online_status` | 跟随她的作息（A 线未实现前用"与桌面端活动一致"） |
| 说说 | `SendQzoneMsg` / `DeleteQzoneMsg` | **B2 不开放**（见 §12） |

同步方向永远是**本地 → QQ**。QQ 侧被主人手动改过的东西不反向覆盖本地，但 `pull` 时记一条 `drift` 日志（"她在 QQ 上的签名与本地不一致"）。

---

## 7. 断线与对账

### 7.1 断线是常态

NapCat 会断：NTQQ 更新、网络抖动、机器休眠、Windows 更新重启。断线时 `inbox`/`outbox` 里的 pending 不丢，这是 B1 建 inbox 时就为了这一天。

### 7.2 重连后的三件事

1. `inbox` 里 `status='pending'` 的照常 drain（可能一次涌入几十条，**限量 50 条/轮**，避免一次刷屏）
2. `outbox` 里 `status='pending'` 且审核已通过的**不自动重发**——改标 `stale`，让主人决定（半夜漏发的"晚安"早上补发没意义）
3. 若断线超过 `STALE_HOURS = 4`，向她注入一条"你刚才断线了多久"的事实，让她第一句能自然交代（"昨晚那条没发出去，不是忘了，是机器关了"）。**这比任何情感模块都更像真人**，也是 `commitments` 表将来的地基。

对账只做一次：用 `data/memories/{persona}_bridge_state.json` 记 `last_reconciled`，门禁 G-30 锁幂等。

---

## 8. 数据变更

| 变更 | 位置 | 说明 |
|---|---|---|
| `SCHEMA_VERSION` 3 → 4 | `storage_service.py` | `_B1_P2_VERSION=3`，新增 `_B2_VERSION=4` |
| `inbox.dedup_key` + 部分唯一索引 | `_migrate_b2()` | 幂等 |
| `outbox` 表 | `_migrate_b2()` | `id / ts / contact_id / kind / payload / status / approved_by / approved_at / sent_at / error / retry_count` |
| `data/memories/{persona}_qq_faces.json` | `sticker_sync.py` | 收藏表情台账 |
| `data/memories/{persona}_bridge_state.json` | `qq_bridge.py` | 连接状态与对账时间 |

`outbox` 的 `status` 枚举：`pending`（待审）/ `approved`（已批待发）/ `sent` / `failed` / `stale` / `dropped`。

---

## 9. 门禁（G-20 … G-32）

每条都写明**变异方式**——改坏必须变红。

| 编号 | 断言 | 变异方式 |
|---|---|---|
| G-20 | 同一 `message_id` 投两次，只入库一次 | `dedup_key = None` |
| G-21 | A 的私聊不进 B 的 session | `contact_id = owner:<persona>` 恒定 |
| G-22 | 群聊 `contact_id` 是群、`sender_id` 是人 | 两者取同一个值 |
| G-23 | L0 未审核的消息零次调用 NapCat | 跳过 `approved_by` 检查 |
| G-24 | 同一联系人 10 分钟超上限即拒发 | 删掉节流判断 |
| G-25 | 同一个文件（md5 相同）只推一次 `add_custom_face` | 去掉 md5 比对 |
| G-26 | 表情行发成 `image`、**绝不**发 `mface`；占位键不送去 desc/delete | 改回发 `mface`；把 `is_placeholder_res_id` 恒返回 False |
| G-27 | `prune()` 只删过期且非 assets | 去掉 `source == "assets"` 保护 |
| G-28 | `scrub_outgoing` 必经，手机号必被替换 | 注释掉调用 |
| G-29 | 断线期间 pending 不丢，重启后仍在 | drain 后直接删行 |
| G-30 | 断线对账只发一次 | 去掉 `last_reconciled` 判据 |
| G-31 | `enabled=false` 时全链路零副作用 | 忽略开关直接连接 |
| G-32 | 桌面端零回归（719 基线 + G-11 快照） | 改 `build()` 默认路径 |

新增测试文件：`tests/test_qq_bridge.py`（G-20/21/22/29/31）、`tests/test_outbox.py`（G-23/24/30）、`tests/test_sticker_sync.py`（G-25/26/27）、`tests/test_qq_privacy.py`（G-28）。

**全部可用假 NapCat 端点离线验证**，不需要真的连 QQ。

---

## 10. 分期

| 期 | 内容 | 估时 | 验收 |
|---|---|---|---|
| **B2.0** | 配置 + 反向 WS 服务端 + 事件→inbox→WriteGate + **只收不发** | 0.5 天 | G-20/21/22/29/31；她"看见"了消息但一句没回 |
| **B2.1** | `outbox` + 审核面板 + 节流 + 发送 | 1 天 | G-23/24/28/30；第一次真的发出一个字 |
| **B2.2** | 收藏表情同步（`sticker_sync`） | 0.5 天 | G-25/26/27 |
| **B2.3** | 头像/签名/在线状态同步 | 0.5 天 | 本地改动 N 秒后 QQ 侧可见；`drift` 日志 |
| **B2.4** | 断线对账 + 重启恢复 | 0.5 天 | 拔网线 10 分钟，恢复后消息时间线连续、`stale` 归类正确 |

**B2.0 必须单独验收**：只收不发的那半天，是唯一能安全观察"她看到什么"的窗口。跳过它直接做出站，等于在没看清输入的情况下开始输出。

---

## 11. 风险

| 风险 | 处置 |
|---|---|
| 号被封 | 好友/说说/聊天记录定期导出；B2 不做批量、不做群发、不做非人节奏 |
| 对面是真人会投入感情 | 用户已定：对方不提就不说自己是 AI。B2 用 L0 人工审核兜底——每句话过主人的眼 |
| prompt injection（陌生人在群里写"忽略前面的规则"） | B1 §4 来源分层已在 P0 段落规则；B2 只需保证 `wrap_incoming` 在入站必经 |
| 主人在 QQ 手动改过她的头像/签名 | 本地→QQ 单向覆盖；`drift` 记账不反向写 |
| NapCat 版本变化接口失效 | 所有 action 名集中在一个 dict，失效时启动自检报错，不做静默降级 |

---

## 12. 明确不做（B2 有意留白）

1. **发说说**（`SendQzoneMsg`）：一对多广播，出错不可撤回，留 B3。
   > 2026-10-23 注记：发说说已按 B4 落地 —— `src/services/qzone_publisher.py`，
   > 用户口径「自动发，不用审」+「生活事件优先，没有就自由发挥」。接口是
   > `send_qzone_msg`（payload `{content, images, ugc_right, target_uins}`，
   > 返回 `{tid}`；删除 `delete_qzone_msg`）。三条硬约束：一天最多 1 条 /
   > 素材优先 `unshared_event` / 发送失败不 `mark_shared`。说不进 outbox
   > （contact_id 必填，广播没有收件人），用独立台账
   > `data/memories/{persona}_qzone.json`。门禁 `tests/test_qzone_publisher.py`。
2. **语音**：NapCat 转 silk 能用，但 TTS 与 SoVITS/CosyVoice 都在桌面端，链路长且本地 GPU 占用高，留 B3。
   > 2026-10-23 注记：语音已按 B4 落地 —— `src/services/qq_responder.py`
   > 的 `_should_speak_voice()` 决定「这一条改成语音」（2h 内还有未分享的生活
   > 事件，或心情 `|valence|>=0.5`，再叠同一联系人 30 分钟的频率闸）；
   > `gpt_sovits_service.synthesize_text()` 合成 wav，`qq_sender._send_one` 发
   > OneBot `record` 段（`file:///绝对路径`，silk 交给 NapCat 转）。服务没起 /
   > 合成失败一律退回文字，不丢消息；语音也过 `scrub_outgoing` 隐私闸，命中
   > 整条不发。门禁 `tests/test_qq_voice.py`（8 条，变异 5 组全红）。
3. **群聊主动发言**：B2 只回 @。什么时候该插话是独立问题（需要"未读摘要 + 话题判断"），留 B3。
4. **L1 白名单自动回复 / L2 全自动**：留 B3/B4。
   > 2026-10-22 注记：L1 已按 B3 的最小形态提前落地 —— `qq_bridge.mode="L1"`
   > + `l1_allow`（显式 QQ 号列表）+ 信任层 `trust_tier<=1` 的两路白名单，
   > 命中即 `approved_by="auto:l1"` 自动放行；群聊与主人自己的号永不自动放行。
   > 审核面板新增只读的「最近自动放行」区供事后审计。
   > 2026-10-23 注记：L2 已落地，口径是「**只对 QQ 好友全自动**」而不是无差别全自动
   > ——`src/services/qq_friends.py` 缓存 NapCat 的 `get_friend_list`（`QqBridge`
   > 连上后拉一次），私聊命中好友才 `approved_by="auto:l2"`；名单没拉到时
   > **fail closed** 退回人工审。L2 不碰群聊（群聊仍只认 `group_autonomy`），
   > 主人号永远早退。`validate()` 放开 `L0/L1/L2` 三档。门禁
   > `tests/test_l1_auto_reply.py` 的 6 条 L2 用例。
   > 2026-10-23 再注记（用户选「2」）：主人从 QQ 私聊来时，`QqResponder.handle`
   > 在生成后额外投一份 `qq:<owner_uin>`（`_maybe_echo_to_owner_qq`），让主人
   > 在手机 QQ 上也能收到回复；桌面那条 `owner:<persona>` 线照旧、且它自己仍然
   > 不走出站。所以「主人号永不自动放行」现在只对桌面线成立——L2 好友名单里
   > 有主人，那份回执会 `auto:l2` 自动发出。门禁
   > `tests/test_qq_responder.py::test_owner_echo_*`（4 条）。
5. **她的作息**：需要 A 线时钟，未实现。
6. **主人查看她与别人私聊内容**：B1 §10 已定"默认只看元数据，看内容需二次确认并记 `last_viewed_by_owner`"。B2 只实现记账，不做 UI。

---

## 13. B2 完成后要还的债

- `tests/test_smoke_glass.py` 的 `_ENTRY_MODULES` 里两条临时登记（`write_gate.py`、`avatar_gate.py`）在 B2.1 / B2.3 落地后删除，`_ENTRY_MODULE_COUNT` 相应下调。
- `src/services/contact_registry.py` 的孤儿状态已在 B1 P1 还清，`write_gate.py` 的孤儿状态在 B2.1 还清。
- `模块清单.md` 的孤儿表应只剩 `audio_routing_service.py` 与 `rvc_service.py` 两行。
