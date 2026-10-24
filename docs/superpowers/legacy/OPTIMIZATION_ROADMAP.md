# 普瑞赛斯 AI Chat Companion — 全面优化路线图

> 基于对整个代码库的深度审计，涵盖架构、性能、UI/UX、AI质量、安全性、可维护性六大维度。

---

## 一、架构级重构（高优先级）

### 1. ChatManager 职责拆分
**现状**：`chat_manager.py` 承担了 15+ 种职责（会话管理、情感分析、记忆、搜索、游戏上下文、反思、后处理……），900+ 行代码。
**方案**：
- 提取 `EmotionEngine` 门面类 — 封装 EmotionAnalyzer + EmotionTracker + MoodEngine + RelationshipStage + EpisodicMemory
- 提取 `ConversationService` — 管理会话 CRUD、分支、导出
- 提取 `ContextBuilder` — 负责系统提示 + 情感注入 + 搜索注入 + 时空注入
- ChatManager 降级为纯编排器：`add_user_message → emotion.analyze → context.build → api.chat → postprocess → memory.update`

### 2. 数据库连接池
**现状**：每次 `add_message` 都 `sqlite3.connect()` + `close()`，频繁 IO。
**方案**：
```python
class StorageService:
    _pool: Dict[str, sqlite3.Connection] = {}

    @contextmanager
    def _get_connection(self):
        thread_id = threading.get_ident()
        conn = self._pool.get(thread_id)
        if conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._pool[thread_id] = conn
        try:
            yield conn
        finally:
            pass  # 不关闭，复用
```
- 开启 WAL 模式提升并发读写性能
- 用 `PRAGMA synchronous=NORMAL` 减少 fsync 次数

### 3. 事件总线（解耦组件）
**现状**：MainWindow 直接调用 ChatManager 方法，ChatView 通过信号连接到 MainWindow，层级混乱。
**方案**：
```python
class EventBus:
    _handlers: Dict[str, List[Callable]] = defaultdict(list)

    @classmethod
    def emit(cls, event: str, data: Any = None):
        for handler in cls._handlers[event]:
            try:
                handler(data)
            except Exception as e:
                print(f"[EventBus] {event} handler error: {e}")

    @classmethod
    def on(cls, event: str, handler: Callable):
        cls._handlers[event].append(handler)
```
事件：`message_sent`, `persona_switched`, `theme_changed`, `game_state_changed`, `emotion_updated`

### 4. 统一错误处理
**现状**：到处是裸 `except Exception`，错误被吞掉。
**方案**：
- 创建 `@retry(max_attempts=3, backoff=1.5)` 装饰器
- 创建 `ErrorHandler` 类，统一记录 + 用户友好提示
- 区分可恢复错误（网络超时）和不可恢复错误（配置损坏）

---

## 二、性能优化（中高优先级）

### 5. 情感词典查找 O(n) → O(1)
**现状**：`_lexicon_match` 遍历 262 个词条，每个都做 `if word in text` 子串匹配。
**方案**：
- 用 Aho-Corasick 自动机做多模式匹配（`ahocorasick` 库）
- 或至少先按词长降序排序，长词优先匹配
- 预编译正则：`re.compile('|'.join(re.escape(w) for w in sorted(lexicon, key=len, reverse=True)))`

### 6. 消息气泡虚拟化
**现状**：所有消息都是 QWidget 实例，500 条消息 = 500 个 QWidget + QLabel + 布局。
**方案**：
- 实现 `VirtualScrollArea`：只渲染可见区域 ± 缓冲区的消息
- 滚动时复用气泡 widget，只更新内容
- 参考 QListView + QAbstractItemView 的虚拟化模式

### 7. save_session 增量更新
**现状**：`save_session` 先 DELETE 全部消息再 INSERT 全部，O(n) 写入。
**方案**：
- 维护消息 dirty flag，只写入变更的消息
- 新消息直接 INSERT，编辑的消息 UPDATE
- 删除的消息 DELETE

### 8. 流式输出渲染优化
**现状**：`display_stream_chunk` 每次 `setText` 都触发完整重排。
**方案**：
- 批量更新：累积 50ms 的 chunk 后一次性 `setText`
- 用 QTextBrowser 替代 QLabel（支持增量追加 HTML）
- 添加打字机光标动画

---

## 三、UI/UX 升级（高优先级）

### 9. Markdown 渲染
**现状**：消息用 `QLabel` + `PlainText`，代码块、加粗、链接全部丢失。
**方案**：
- 引入 `QTextBrowser` 替代 QLabel
- 自定义 Markdown → HTML 转换器（支持代码块、加粗、斜体、链接、列表）
- 代码块语法高亮（用 Pygments 生成 HTML）
- 添加代码块右上角复制按钮

### 10. 消息动画
**现状**：消息出现无动画，硬生生插入。
**方案**：
- 新消息淡入 + 上滑动画（QPropertyAnimation opacity + pos）
- AI 正在输入时显示三点跳动动画（…）
- 消息发送后用户气泡从右侧滑入

### 11. 流式打字机效果
**现状**：流式输出就是文字拼接，无视觉反馈。
**方案**：
- 添加闪烁光标 `▌` 在流式文本末尾
- 流式结束后光标淡出
- 首个 token 到达前显示骨架屏 shimmer

### 12. 搜索增强
**现状**：搜索只改变边框颜色，无法导航。
**方案**：
- 底部搜索栏（Ctrl+F）替代弹窗
- 上/下翻匹配结果
- 搜索结果计数 "3/17"
- 滚动到匹配位置并高亮

### 13. 侧边栏会话列表
**现状**：侧边栏只有 3 个导航按钮，无会话管理。
**方案**：
- 侧边栏展开后显示会话历史列表
- 每个会话显示：标题、最后消息预览、时间
- 支持右键菜单：重命名、删除、导出
- 新建会话按钮

### 14. 设置面板功能完善
**现状**：设置面板的模型页、语音页、云端页基本是空壳。
**方案**：
- 模型页：显示当前模型名、VRAM 占用、推理速度；GPU layers 实时调节
- 角色页：显示角色头像、描述卡片；点击切换+编辑
- 语音页：TTS 引擎选择、试听、音量调节
- 外观页：字体大小实时预览、自定义主题色
- 云端页：API 连接测试按钮、显示当前 provider 状态

### 15. 消息增强功能
- **表情回应**：长按消息添加 emoji 反应（👍❤️😂😮😢）
- **消息编辑**：用户消息支持编辑后重新发送
- **消息固定**：重要消息可固定，固定消息在记忆中权重更高
- **消息转发**：转发到其他角色会话

---

## 四、AI 质量提升（高优先级）

### 16. 系统提示重构
**现状**：PromptBuilder 拼接字符串，无 token 计数，可能超出上下文窗口。
**方案**：
```python
class PromptBuilderV2:
    MAX_CONTEXT_TOKENS = 4000

    @staticmethod
    def build(context: PromptContext) -> str:
        sections = [
            PrioritySection(Priority.P0, "persona", persona.system_prompt, weight=1.0),
            PrioritySection(Priority.P0, "mood", mood_context, weight=0.9),
            PrioritySection(Priority.P1, "relationship", relationship_context, weight=0.7),
            PrioritySection(Priority.P1, "emotion", emotion_context, weight=0.7),
            PrioritySection(Priority.P2, "memories", memory_context, weight=0.5),
            PrioritySection(Priority.P2, "game", game_context, weight=0.4),
        ]
        # 贪心装箱：按优先级+权重排序，在 token 预算内塞入尽可能多的内容
        return PromptPacker.pack(sections, PromptBuilderV2.MAX_CONTEXT_TOKENS)
```
- 使用 `tiktoken` 或字符比率估算 token 数
- 低优先级内容在预算不足时被裁剪

### 17. 向量记忆检索（RAG）
**现状**：`MemoryService.build_deep_context` 关键词匹配，召回率低。
**方案**：
- 使用 `sentence-transformers` 生成对话 embedding
- SQLite + FAISS/Annoy 做向量检索
- 记忆格式：`{text, embedding, timestamp, importance, recall_count}`
- 检索时 top-K 相似记忆注入系统提示

### 18. 情感分析升级
**现状**：纯规则 VAD 词典，对复杂句式无力。
**方案**：
- 保留规则层作为快速通道（<1ms）
- 添加本地 transformer 模型（如 `uer/roberta-base-finetuned-jd-binary-chinese`）做情感分类
- 异步推理，不阻塞 UI
- 规则层 + 模型层结果加权融合

### 19. 对话质量自评估
**现状**：AI 自我反思只在每 20 轮触发一次，且结果只存日志。
**方案**：
- 每轮回复后异步评估：自然度、一致性、情感匹配度
- 低质量回复自动触发重新生成
- 评估结果反馈到 PromptBuilder（"上次回复太正式了，这次要更口语化"）

### 20. 去 AI 味增强
**现状**：`_humanize_response` 用正则替换，可能会误伤正常文本。
**方案**：
- 基于句法分析的结构检测（而非纯正则）
- 添加更多中文 AI 味模式（"作为一个AI"、"值得注意的是"、"总而言之"）
- 上下文感知：如果前面的对话很正式，不做口语化处理
- 添加「人设一致性检查」：确保后处理不破坏人设语气

---

## 五、安全性加固（中优先级）

### 21. API 密钥安全
**现状**：`config.py` 有 `ENABLE_ENCRYPTION = True`，但密钥仍以 JSON 明文存储。
**方案**：
- 启用 AES-256-CBC 加密存储（已有 CryptoUtils 但未使用）
- 运行时密钥仅存内存，不写入磁盘
- 添加密钥轮换机制

### 22. 输入验证
**现状**：用户输入直接传递到 API 和数据库。
**方案**：
- SQL 参数化查询（已部分实现，需检查所有路径）
- API 消息内容长度限制 + 截断
- 文件路径验证（防止路径遍历）
- HTML/脚本注入防护（用于 Markdown 渲染时）

### 23. 日志系统
**现状**：`print()` 散落各处，无级别区分，无持久化。
**方案**：
```python
import logging

logger = logging.getLogger("puresis")
logger.setLevel(logging.DEBUG)

# 文件 handler — 滚动日志
fh = RotatingFileHandler("logs/puresis.log", maxBytes=5*1024*1024, backupCount=3)
fh.setLevel(logging.DEBUG)

# 控制台 handler
ch = logging.StreamHandler()
ch.setLevel(logging.INFO)

formatter = logging.Formatter('[%(asctime)s] %(name)s %(levelname)s: %(message)s')
fh.setFormatter(formatter)
ch.setFormatter(formatter)
logger.addHandler(fh)
logger.addHandler(ch)
```
- 替换所有 `print()` 为 `logger.debug/info/warning/error`
- 日志文件自动滚动（5MB × 3）

---

## 六、代码质量（中优先级）

### 24. 类型注解
**现状**：大部分函数无类型注解。
**方案**：
- 核心模块（api_client, chat_manager, storage_service）添加完整类型注解
- 使用 `mypy` 做静态检查
- 添加 `py.typed` 标记

### 25. 单元测试
**现状**：无测试。
**方案**：
- `test_emotion_analyzer.py` — 测试 VAD 词典匹配、上下文修正、反讽检测
- `test_prompt_builder.py` — 测试 token 预算、优先级裁剪
- `test_storage_service.py` — 测试 CRUD、备份恢复
- `test_de_ai_processor.py` — 测试正则替换的准确性
- 使用 `pytest` + `pytest-qt` 测试 GUI 组件

### 26. 重复代码消除
- `_humanize_response` 在 chat_manager.py 中出现两次（非流式 + 流式）
- 样式字符串在 styles.py 和 settings_panel.py 中重复
- 提取公共工具函数到 `src/utils/`

### 27. 旧 API 兼容层清理
**现状**：`styles.py` 保留了大量旧 API（`COLORS`, `FONTS`, `get_theme_colors`）。
**方案**：
- 迁移所有引用到新 API (`theme()`)
- 删除旧 API 兼容层

---

## 七、新功能（低优先级但高价值）

### 28. 对话导出/导入
- 导出格式：JSON（完整）、Markdown（人类可读）、TXT（纯文本）
- 导入：从 JSON 恢复会话
- 批量导出所有人设的所有会话

### 29. 快捷键系统
| 快捷键 | 功能 |
|--------|------|
| Ctrl+N | 新建会话 |
| Ctrl+F | 搜索消息 |
| Ctrl+T | 切换主题 |
| Ctrl+Enter | 重新生成 |
| Ctrl+Shift+D | 清空当前会话 |
| Ctrl+1-4 | 切换人设 |
| Esc | 关闭面板 |

### 30. 统计仪表盘
- 对话总数、消息总数、平均消息长度
- 情感趋势图（最近 7 天的 valence 变化）
- 活跃时间热力图
- 人设使用频率饼图

### 31. 通知系统增强
- 桌面通知（主动消息时）
- 声音通知（可配置）
- 通知免打扰时段

### 32. 多语言支持
- UI 文本国际化（i18n）
- 检测用户语言自动切换
- 人设支持多语言系统提示

---

## 实施优先级矩阵

| 优先级 | 任务 | 预计工时 | 影响 |
|--------|------|----------|------|
| P0 | #9 Markdown渲染 | 4h | 极高 — 聊天体验核心 |
| P0 | #16 系统提示重构 | 3h | 高 — AI回复质量 |
| P0 | #5 情感词典优化 | 1h | 中 — 减少CPU开销 |
| P0 | #23 日志系统 | 2h | 高 — 调试效率 |
| P1 | #1 ChatManager拆分 | 6h | 高 — 可维护性 |
| P1 | #2 数据库连接池 | 2h | 中 — 性能 |
| P1 | #10 消息动画 | 3h | 高 — 用户体验 |
| P1 | #11 流式打字机 | 2h | 中 — 用户体验 |
| P1 | #14 设置面板完善 | 4h | 中 — 功能完整性 |
| P1 | #17 向量记忆检索 | 6h | 高 — AI质量 |
| P2 | #3 事件总线 | 3h | 中 — 架构解耦 |
| P2 | #6 消息虚拟化 | 6h | 中 — 大量消息时性能 |
| P2 | #12 搜索增强 | 3h | 中 — 用户体验 |
| P2 | #13 侧边栏会话列表 | 4h | 中 — 功能 |
| P2 | #15 消息增强 | 4h | 中 — 功能 |
| P2 | #22 输入验证 | 2h | 中 — 安全性 |
| P3 | #18 情感分析升级 | 6h | 中 — AI质量 |
| P3 | #28 导出导入 | 3h | 低 — 功能 |
| P3 | #29 快捷键 | 1h | 低 — 便利性 |
| P3 | #30 统计仪表盘 | 4h | 低 — 功能 |

**总计**：~70 小时工作量

---

## 立即可执行的快速收益（< 2小时）

1. **情感词典正则预编译** — 即时减少 90% 的匹配开销
2. **SQLite WAL 模式** — 一行代码提升并发性能
3. **流式输出批量更新** — 50ms 节流减少 80% 的 setText 调用
4. **日志系统** — 替换 print()，立即提升调试效率
5. **系统提示 token 计数** — 防止上下文溢出
