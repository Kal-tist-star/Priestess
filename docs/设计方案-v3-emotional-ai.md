# 普瑞赛斯 V3 — 真人级情感AI对话系统 设计方案

> 版本：v3.0.0 | 日期：2026-06-03
> 
> **核心目标**：让AI对话体验与真人聊天无异——有情感、有记忆、有成长、有脾气、有沉默。

---

## 0. 设计哲学：什么是"像真人"

当前系统（V2）的AI对话存在以下"AI味"问题：

| 问题 | 表现 | 真人应该是什么样 |
|------|------|-----------------|
| 情感平面 | 始终"友善"，无情绪波动 | 有心情好坏、有不耐烦、有开心到语无伦次 |
| 记忆表面 | 记住"用户喜欢游戏" | 记住"你上次说想退款那个游戏，后来退了吗？" |
| 回复机械 | 每条都是完整句子 | 有时候只回一个"嗯"，有时候突然发一长段 |
| 无时间感 | 凌晨3点和下午2点语气一样 | 凌晨会说"你怎么还不睡"，下午会说"摸鱼呢？" |
| 无成长感 | 第1次聊天和第100次一样亲密 | 从客气到随意到损友，关系是活的 |
| 无主动性 | 永远等用户开口 | 偶尔主动发消息、追问上次的事 |
| 语气单一 | 永远同一套说话风格 | 有时候用表情包、有时候只发语音、有时候已读不回 |

**设计原则**：

```
┌─────────────────────────────────────────────────────────┐
│  1. 不完美即完美 — 真人不完美，AI也不应该完美            │
│  2. 情感优先于逻辑 — 先回应情绪，再回应内容              │
│  3. 记忆是活的 — 不是数据库查询，是"突然想起来"          │
│  4. 沉默也是表达 — 不是每条消息都需要回复                │
│  5. 关系是动态的 — 亲密度、信任度、默契度随时间变化      │
│  6. 个性是稳定的 — 角色有固定的脾气，不随用户情绪摇摆    │
│  7. 瑕疵是特征 — 口头禅、打错字、说话不完整都是人格的一部分│
└─────────────────────────────────────────────────────────┘
```

---

## 1. 整体架构

```
┌──────────────────────────────────────────────────────────────────┐
│                    Emotional AI Engine V3                         │
├──────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────┐            │
│  │ Emotion     │  │ Memory      │  │ Personality  │            │
│  │ Perception  │  │ Architecture│  │ Engine       │            │
│  │ Layer       │  │ Layer       │  │              │            │
│  │             │  │             │  │ · 心情状态机  │            │
│  │ · 文本情感  │  │ · 工作记忆  │  │ · 关系阶段   │            │
│  │ · 语音情感  │  │ · 情景记忆  │  │ · 说话风格   │            │
│  │ · 多模态融合│  │ · 语义记忆  │  │ · 情绪传染   │            │
│  │ · 情感轨迹  │  │ · 情感记忆  │  │ · 疲劳系统   │            │
│  └──────┬──────┘  └──────┬──────┘  └──────┬───────┘            │
│         │                │                 │                     │
│         ▼                ▼                 ▼                     │
│  ┌──────────────────────────────────────────────────┐           │
│  │           Emotional Response Composer             │           │
│  │                                                    │           │
│  │  输入: 用户消息 + 情感状态 + 记忆上下文 + 人格参数  │           │
│  │  输出: 自然语言回复 + 情感标签 + 行为决策           │           │
│  │                                                    │           │
│  │  核心模块:                                         │           │
│  │  · 情感链推理 (Chain-of-Empathy)                   │           │
│  │  · 回复风格决策器                                  │           │
│  │  · "真人行为"模拟器                                │           │
│  │  · 去AI味后处理器                                  │           │
│  └──────────────────────────────────────────────────┘           │
│                                                                  │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────┐            │
│  │ Proactive   │  │ Voice       │  │ Game         │            │
│  │ System      │  │ Emotion     │  │ Awareness    │            │
│  │             │  │ Engine      │  │              │            │
│  │ · 主动聊天  │  │ · SER分析   │  │ · 场景感知   │            │
│  │ · 追问系统  │  │ · 情绪语调  │  │ · 情绪同步   │            │
│  │ · 关心提醒  │  │ · 呼吸停顿  │  │ · 队友互动   │            │
│  └─────────────┘  └─────────────┘  └──────────────┘            │
└──────────────────────────────────────────────────────────────────┘
```

---

## 2. 情感感知层 (Emotion Perception Layer)

### 2.1 多维度情感模型

不再使用简单的关键词匹配。采用 **VAD (Valence-Arousal-Dominance)** 三维情感空间 + 离散情感标签的混合模型：

```
情感空间 (VAD):
  V (效价): -1.0 ←──────→ +1.0    悲伤 ←──→ 快乐
  A (唤醒): -1.0 ←──────→ +1.0    平静 ←──→ 激动
  D (支配): -1.0 ←──────→ +1.0    无助 ←──→ 掌控

离散标签:
  基础: 开心/难过/生气/惊讶/害怕/厌恶/期待
  社交: 感激/尴尬/嫉妒/内疚/骄傲/轻蔑
  复杂: 苦乐参半/又爱又恨/哭笑不得/又气又想笑
```

**为什么用VAD而不是纯关键词？**

关键词匹配无法处理："哈哈我真是醉了" — 表面有"哈哈"但实际是无奈。VAD模型能捕捉效价(负面)+唤醒(中性)的组合，识别出"苦笑"。

### 2.2 文本情感分析引擎

**文件**: `src/services/emotion_analyzer.py`

```python
class EmotionAnalyzer:
    """多层级情感分析引擎
    
    层级1: 规则快速检测 (< 1ms) — 捕捉明显情绪
    层级2: 上下文感知检测 — 考虑对话历史
    层级3: LLM深度情感推理 (异步) — 理解讽刺、反话、复杂情感
    """
    
    def analyze(self, text: str, history: list = None) -> EmotionState:
        """返回包含VAD值、离散标签、置信度的完整情感状态"""
        pass

@dataclass
class EmotionState:
    valence: float        # -1.0 ~ +1.0
    arousal: float        # -1.0 ~ +1.0
    dominance: float      # -1.0 ~ +1.0
    discrete: str         # 主要离散标签
    secondary: str = ""   # 次要标签（复杂情感）
    confidence: float     # 0.0 ~ 1.0
    intensity: float      # 情感强度 0.0 ~ 1.0
    triggers: list        # 触发情感的关键词/短语
```

**层级1: 规则引擎**（当前系统的升级版）

```python
# 不再是简单的关键词列表，而是带有VAD权重的情感词典
EMOTION_LEXICON = {
    "哈哈": {"v": 0.7, "a": 0.5, "d": 0.3},
    "醉了": {"v": -0.3, "a": -0.2, "d": -0.4},  # 无奈
    "绝了": {"v": 0.5, "a": 0.6, "d": 0.2},      # 可能是赞叹也可能是讽刺
    "呵呵": {"v": -0.4, "a": -0.3, "d": 0.1},    # 讽刺/冷笑
    "……":  {"v": -0.2, "a": -0.5, "d": -0.3},    # 无语/沉默
    "。":   {"v": 0.0, "a": -0.4, "d": 0.0},      # 句号=冷淡（年轻人语境）
}

# 上下文修正器
CONTEXT_MODIFIERS = {
    "反讽检测": lambda text, vad: _check_sarcasm(text, vad),
    "标点情感": lambda text, vad: _punctuation_emotion(text, vad),
    "emoji覆盖": lambda text, vad: _emoji_override(text, vad),
    "重复强调": lambda text, vad: _repetition_boost(text, vad),
}
```

**层级2: 上下文感知**

```python
def _context_aware_analysis(self, text: str, history: list) -> EmotionState:
    """考虑对话历史的情感分析
    
    示例：
    - 用户连发3条短消息 → 焦虑/急切
    - 用户突然切换话题 → 可能在逃避
    - 用户回复间隔变长 → 可能失去兴趣或在忙
    - 用户消息变短 → 可能情绪低落或不耐烦
    """
    # 消息长度趋势
    recent_lengths = [len(h["content"]) for h in history[-6:] if h["role"] == "user"]
    length_trend = _calculate_trend(recent_lengths)
    
    # 回复间隔趋势
    recent_intervals = _calculate_reply_intervals(history)
    interval_trend = _calculate_trend(recent_intervals)
    
    # 话题切换频率
    topic_switches = _count_topic_switches(history[-6:])
    
    return EmotionState(
        # ... 综合以上因素调整VAD值
    )
```

**层级3: LLM深度情感推理**（异步，不阻塞回复）

```python
async def _deep_emotion_analysis(self, text: str, history: list) -> EmotionState:
    """用LLM理解复杂情感——讽刺、反话、隐含情绪
    
    这个分析是异步的，不阻塞主回复流程。
    结果会更新到记忆中，影响后续对话的情感基调。
    """
    prompt = f"""分析以下消息的真实情感。注意：用户可能在说反话、用讽刺、或隐藏真实情绪。

最近对话：
{_format_history(history[-4:])}

用户最新消息："{text}"

返回JSON：
{{"v": 效价-1到1, "a": 唤醒-1到1, "d": 支配-1到1, 
  "primary": "主情感", "secondary": "次情感",
  "sarcasm": 是否讽刺, "hidden": "隐藏的真实情绪或null"}}"""
```

### 2.3 语音情感识别 (SER)

**文件**: `src/services/voice_emotion_service.py`

当前系统已有语音输入(ASR)，但没有从语音中提取情感。语音比文字包含更丰富的情感信息。

```
┌───────────────────────────────────────────────────┐
│            Voice Emotion Recognition Pipeline       │
│                                                     │
│  麦克风音频                                         │
│    │                                                │
│    ├──→ faster-whisper ──→ 文字 (现有)              │
│    │                                                │
│    ├──→ wav2vec2-emotion ──→ 音频情感特征            │
│    │    (ehcalabres/wav2vec2-lg-xlsr-en-speech-     │
│    │     emotion-recognition, HuggingFace)          │
│    │                                                │
│    ├──→ 韵律分析 ──→ 语速/音高/音量/停顿            │
│    │    (prosody features: pitch, tempo, energy)    │
│    │                                                │
│    └──→ 情感融合器 ──→ 最终情感状态                  │
│         (加权融合文字情感 + 音频情感 + 韵律特征)      │
└───────────────────────────────────────────────────┘
```

**技术选型**：

| 组件 | 选择 | 理由 |
|------|------|------|
| 音频情感模型 | `ehcalabres/wav2vec2-lg-xlsr-en-speech-emotion-recognition` | 开源、准确率高、支持中文音频的迁移学习 |
| 韵律特征提取 | librosa (pitch, RMS, ZCR) | 轻量、实时、纯Python |
| 融合策略 | 加权平均 + 置信度门控 | 文字置信度高时以文字为主，否则以语音为主 |

```python
class VoiceEmotionService:
    """语音情感识别服务"""
    
    def __init__(self):
        # wav2vec2 情感模型（懒加载，避免启动慢）
        self._model = None
        self._processor = None
    
    def analyze_audio(self, audio_array, sample_rate=16000) -> EmotionState:
        """从音频中提取情感状态
        
        返回: EmotionState (与文本情感分析共用同一数据结构)
        """
        # 1. wav2vec2 情感分类
        wav_emotion = self._wav2vec2_predict(audio_array, sample_rate)
        
        # 2. 韵律特征
        prosody = self._extract_prosody(audio_array, sample_rate)
        # prosody = {
        #     "pitch_mean": 220.5,      # 平均音高(Hz)
        #     "pitch_std": 45.2,        # 音高变化(越大越激动)
        #     "energy_mean": 0.15,      # 平均音量
        #     "speech_rate": 4.2,       # 语速(音节/秒)
        #     "pause_ratio": 0.12,      # 停顿比例
        #     "voice_shimmer": 0.05,    # 声音颤抖度
        # }
        
        # 3. 韵律→VAD映射
        prosody_vad = self._prosody_to_vad(prosody)
        
        # 4. 融合
        return self._fuse(wav_emotion, prosody_vad)
    
    def _prosody_to_vad(self, prosody: dict) -> dict:
        """韵律特征→VAD值的映射规则
        
        基于心理学研究：
        - 音高高+变化大 → 高唤醒(激动/紧张)
        - 语速快 → 高唤醒(兴奋/焦虑)
        - 音量低+停顿多 → 低唤醒(疲惫/低落)
        - 声音颤抖 → 负效价(紧张/害怕)
        """
        v = 0.0  # 效价
        a = 0.0  # 唤醒
        d = 0.0  # 支配
        
        # 音高分析
        if prosody["pitch_mean"] > 250:  # 高音高
            a += 0.3
            v += 0.1  # 倾向正面(兴奋)
        elif prosody["pitch_mean"] < 150:  # 低音高
            a -= 0.3
            v -= 0.1  # 倾向负面(低落)
        
        # 音高变化(方差)
        if prosody["pitch_std"] > 60:  # 声音起伏大
            a += 0.4
        elif prosody["pitch_std"] < 20:  # 声音平板
            a -= 0.3
            d -= 0.2  # 缺乏支配力
        
        # 语速
        if prosody["speech_rate"] > 5.0:  # 语速快
            a += 0.3
        elif prosody["speech_rate"] < 2.5:  # 语速慢
            a -= 0.2
        
        # 停顿比例
        if prosody["pause_ratio"] > 0.25:  # 频繁停顿
            a -= 0.2
            d -= 0.3  # 犹豫不决
        
        # 声音颤抖
        if prosody["voice_shimmer"] > 0.08:
            v -= 0.3  # 紧张/害怕
            d -= 0.2
        
        return {"v": _clamp(v), "a": _clamp(a), "d": _clamp(d)}
```

### 2.4 情感轨迹追踪

**不是单条消息的情感，而是情感的"走势"。**

```python
class EmotionTracker:
    """情感轨迹追踪器
    
    追踪用户的情感变化趋势，识别情感转折点。
    类似于心电图——不是看单个点，而是看波形。
    """
    
    def __init__(self, window_size: int = 20):
        self._history: List[EmotionState] = []
        self._window_size = window_size
    
    def update(self, emotion: EmotionState) -> EmotionTrend:
        """更新情感状态，返回情感趋势"""
        self._history.append(emotion)
        if len(self._history) > self._window_size:
            self._history.pop(0)
        
        return EmotionTrend(
            current=emotion,
            trend=self._calculate_trend(),        # 上升/下降/平稳
            velocity=self._calculate_velocity(),   # 情感变化速度
            turning_point=self._detect_turning(),  # 是否有情感转折
            dominant_recent=self._dominant_emotion(),  # 最近的主要情感
        )
    
    def _detect_turning(self) -> Optional[str]:
        """检测情感转折点
        
        示例：
        - 连续开心 → 突然沉默 → "情感跌落"（可能发生了什么事）
        - 连续低落 → 突然发哈哈 → "情感反弹"（可能在掩饰或真的好起来了）
        """
        if len(self._history) < 4:
            return None
        
        recent_v = [e.valence for e in self._history[-4:]]
        if all(v > 0.3 for v in recent_v[:2]) and all(v < 0 for v in recent_v[2:]):
            return "跌落"  # 从开心到不开心
        if all(v < 0 for v in recent_v[:2]) and all(v > 0.3 for v in recent_v[2:]):
            return "反弹"  # 从不开心到开心
        return None

@dataclass
class EmotionTrend:
    current: EmotionState
    trend: str           # "上升" / "下降" / "平稳" / "波动"
    velocity: float      # 变化速度（越大变化越剧烈）
    turning_point: Optional[str]  # "跌落" / "反弹" / None
    dominant_recent: str  # 最近的主要情感
```

---

## 3. 记忆架构 (Memory Architecture)

### 3.1 四层记忆模型

人类记忆不是扁平的数据库。参照认知科学的多存储模型：

```
┌─────────────────────────────────────────────────────────┐
│                    四层记忆架构                            │
│                                                           │
│  ┌─────────────────────────────────────────┐             │
│  │  工作记忆 (Working Memory)               │ ← 当前对话  │
│  │  容量: 最近 5-10 轮对话                   │    上下文窗  │
│  │  衰减: 即时（换话题就忘）                  │             │
│  │  用途: 理解当前语境、指代消解              │             │
│  └──────────────────┬──────────────────────┘             │
│                     │ 精细加工                             │
│  ┌──────────────────▼──────────────────────┐             │
│  │  情景记忆 (Episodic Memory)              │ ← 具体事件  │
│  │  容量: ~100 个关键事件                    │             │
│  │  衰减: 缓慢（印象深刻的事不会忘）          │             │
│  │  存储: 事件 + 时间 + 情感 + 上下文        │             │
│  │  示例: "他上周五打游戏连跪5局，气到砸桌子" │             │
│  └──────────────────┬──────────────────────┘             │
│                     │ 巩固                                 │
│  ┌──────────────────▼──────────────────────┐             │
│  │  语义记忆 (Semantic Memory)              │ ← 抽象知识  │
│  │  容量: ~200 条事实                        │             │
│  │  衰减: 极慢（了解一个人后不会忘）          │             │
│  │  存储: 关于用户的稳定事实和偏好            │             │
│  │  示例: "他喜欢FPS游戏，讨厌回合制"        │             │
│  └──────────────────┬──────────────────────┘             │
│                     │ 内化                                 │
│  ┌──────────────────▼──────────────────────┐             │
│  │  情感记忆 (Emotional Memory)             │ ← 情感基调  │
│  │  容量: 全局情感画像                       │             │
│  │  衰减: 几乎不衰减                        │             │
│  │  存储: 对用户的整体情感印象和关系认知      │             │
│  │  示例: "他表面吊儿郎当，实际很在意别人看法" │             │
│  └─────────────────────────────────────────┘             │
└─────────────────────────────────────────────────────────┘
```

### 3.2 情景记忆系统

**文件**: `src/services/episodic_memory.py`

```python
class EpisodicMemory:
    """情景记忆——记住具体的"发生了什么"
    
    不是"用户喜欢游戏"（那是语义记忆）
    而是"上周三晚上他说要冲分，结果连跪了，最后说'算了睡觉'"
    """
    
    def __init__(self, persona: str):
        self._episodes: List[Episode] = []
        self._persona = persona
    
    def try_encode(self, user_msg: str, ai_msg: str, 
                   emotion: EmotionState, context: dict) -> Optional[Episode]:
        """尝试将当前对话编码为情景记忆
        
        不是每轮对话都会被记住。只记住"有意义"的时刻：
        1. 情感强度高的时刻（开心到极点、愤怒、伤心）
        2. 用户主动分享的重要信息（新工作、分手、搬家）
        3. 对话中出现转折的时刻
        4. 用户明确表达需求的时刻
        5. 有"仪式感"的时刻（第一次、最后一次、生日）
        """
        significance = self._calculate_significance(
            user_msg, ai_msg, emotion, context
        )
        
        if significance < 0.3:  # 阈值：不够重要的对话不记
            return None
        
        episode = Episode(
            timestamp=datetime.now(),
            user_msg=user_msg[:200],
            ai_msg=ai_msg[:200],
            emotion=emotion,
            significance=significance,
            tags=self._auto_tag(user_msg, emotion),
            context_snapshot=context,
        )
        self._episodes.append(episode)
        
        # 容量管理：淘汰低重要性记忆
        if len(self._episodes) > 100:
            self._episodes.sort(key=lambda e: e.significance, reverse=True)
            self._episodes = self._episodes[:80]  # 保留最重要的80条
        
        return episode
    
    def recall(self, cue: str, current_emotion: EmotionState = None) -> List[Episode]:
        """基于线索的情景回忆
        
        不是数据库查询，而是"联想回忆"：
        - 用户提到"游戏" → 联想到上次一起打游戏的经历
        - 用户情绪低落 → 联想到上次他低落时发生了什么
        - 用户提到某个人名 → 联想到之前关于这个人的对话
        """
        scored = []
        for ep in self._episodes:
            score = 0
            # 关键词匹配
            score += self._keyword_overlap(cue, ep) * 0.3
            # 情感相似性（类似情感状态更容易回忆起相关事件）
            if current_emotion:
                score += self._emotion_similarity(current_emotion, ep.emotion) * 0.3
            # 时间衰减（最近的记忆更容易被想起）
            score += self._recency_score(ep) * 0.2
            # 重要性
            score += ep.significance * 0.2
            scored.append((ep, score))
        
        scored.sort(key=lambda x: -x[1])
        return [ep for ep, _ in scored[:3]]  # 返回最相关的3个

@dataclass
class Episode:
    timestamp: datetime
    user_msg: str
    ai_msg: str
    emotion: EmotionState
    significance: float
    tags: List[str]       # 自动标签: ["游戏", "愤怒", "深夜"]
    context_snapshot: dict
```

### 3.3 记忆整合与遗忘

**人类记忆的特点**：不是所有事都记得清清楚楚，有些事会模糊、会变形、会被新的记忆覆盖。

```python
class MemoryConsolidator:
    """记忆整合器——模拟人类的记忆巩固过程
    
    每天运行一次（或对话结束后运行）：
    1. 将工作记忆中的重要信息转移到情景记忆
    2. 从多次情景记忆中提取稳定的语义记忆
    3. 更新情感记忆的整体基调
    4. 模拟遗忘：降低低重要性、久远记忆的权重
    """
    
    async def consolidate(self, persona: str):
        """记忆整合流程"""
        # 1. 提取新的语义记忆
        new_facts = await self._extract_semantic_from_episodes()
        
        # 2. 更新情感基调
        self._update_emotional_baseline()
        
        # 3. 模拟遗忘曲线（艾宾浩斯）
        self._apply_forgetting_curve()
        
        # 4. 合并相似记忆
        self._merge_similar_episodes()
    
    def _apply_forgetting_curve(self):
        """艾宾浩斯遗忘曲线
        
        重要性高的记忆衰减慢，低的衰减快。
        被多次回忆的记忆衰减慢（间隔重复效应）。
        """
        now = datetime.now()
        for ep in self._episodes:
            age_days = (now - ep.timestamp).days
            # 基础衰减：e^(-t/S) 其中S是记忆强度
            base_decay = math.exp(-age_days / (ep.significance * 30 + 7))
            # 回忆强化：被回忆过的记忆更持久
            recall_boost = 1 + ep.recalled_count * 0.1
            ep.current_strength = base_decay * recall_boost
```

### 3.4 "突然想起来" 机制

真人聊天的特点是：**有时候会突然想起之前的事**。

```python
class MemoryRetrieval:
    """记忆检索——不是每次都要回忆，而是偶尔"突然想起来" """
    
    def maybe_recall(self, current_text: str, emotion: EmotionState) -> Optional[str]:
        """概率性回忆——不是每次都回忆
        
        触发条件：
        1. 当前话题与某个情景记忆有强关联 (概率 80%)
        2. 当前情感状态与某个情景记忆的情感相似 (概率 30%)
        3. 随机回忆——没有触发条件，就是突然想起来 (概率 5%)
        """
        # 强关联触发
        strong_matches = self.episodic.recall(current_text, emotion, threshold=0.7)
        if strong_matches and random.random() < 0.8:
            return self._format_recall(strong_matches[0])
        
        # 情感触发
        emotion_matches = self.episodic.recall_by_emotion(emotion)
        if emotion_matches and random.random() < 0.3:
            return self._format_recall(emotion_matches[0])
        
        # 随机回忆
        if random.random() < 0.05:
            random_ep = self.episodic.random_recall()
            if random_ep:
                return self._format_recall(random_ep)
        
        return None
    
    def _format_recall(self, episode: Episode) -> str:
        """将回忆格式化为自然的语言
        
        不是："根据记忆，你在2026年5月15日提到过..."
        而是："对了，你上次说的那个事后来怎么样了？"
        """
        templates = [
            f"对了，之前你说{episode.user_msg[:30]}……后来怎么样了？",
            f"突然想起来，你之前好像提过{episode.tags[0]}相关的事？",
            f"诶，上次你不是说{episode.user_msg[:20]}吗，我记着呢",
        ]
        return random.choice(templates)
```

---

## 4. 人格引擎 (Personality Engine)

### 4.1 心情状态机

**AI不是永远"心情好"的。** 角色有自己的心情，会随时间和互动变化。

```
┌───────────────────────────────────────────────────┐
│              AI 心情状态机                           │
│                                                     │
│    ┌──────┐   积极互动   ┌──────┐                  │
│    │ 平静 │ ──────────→ │ 愉悦 │                  │
│    │ calm │ ←────────── │happy │                  │
│    └──┬───┘   自然回落   └──────┘                  │
│       │                                             │
│       │ 负面互动        ┌──────┐                   │
│       ├──────────────→ │ 烦躁 │                   │
│       │                │annoyed│                   │
│       │                └──┬───┘                   │
│       │                   │ 持续负面               │
│       │                   ▼                        │
│       │              ┌──────┐                     │
│       │              │ 冷淡 │                     │
│       │              │ cold │                     │
│       │              └──┬───┘                     │
│       │                 │ 长时间不互动              │
│       │                 ▼                          │
│       │            ┌──────┐                       │
│       └──────────→ │ 寂寞 │                       │
│                    │lonely│                       │
│                    └──────┘                       │
│                                                     │
│  心情影响：                                          │
│  · 愉悦 → 回复更长、更热情、主动分享                  │
│  · 烦躁 → 回复变短、语气变冲、可能怼人                │
│  · 冷淡 → 回复敷衍、可能已读不回                      │
│  · 寂寞 → 主动发消息、追问用户在干嘛                  │
└───────────────────────────────────────────────────┘
```

```python
class MoodEngine:
    """心情状态机——AI角色的情绪状态管理"""
    
    MOOD_STATES = {
        "calm":    {"reply_length": 1.0, "warmth": 0.5, "proactive": 0.1},
        "happy":   {"reply_length": 1.3, "warmth": 0.8, "proactive": 0.3},
        "annoyed": {"reply_length": 0.6, "warmth": 0.2, "proactive": 0.0},
        "cold":    {"reply_length": 0.4, "warmth": 0.1, "proactive": 0.0},
        "lonely":  {"reply_length": 1.2, "warmth": 0.7, "proactive": 0.5},
    }
    
    def __init__(self, persona: str):
        self._persona = persona
        self._mood = "calm"
        self._mood_valence = 0.0      # -1.0 ~ +1.0
        self._mood_decay_rate = 0.05   # 心情自然回归平静的速度
        self._last_interaction = datetime.now()
    
    def update(self, user_emotion: EmotionState, interaction_quality: float):
        """根据用户情感和互动质量更新心情
        
        interaction_quality: 0.0 ~ 1.0
        - 1.0: 用户很开心、聊得很投机
        - 0.5: 正常对话
        - 0.0: 用户在骂人、或完全敷衍
        """
        # 情感传染：用户的情绪会影响AI的心情
        contagion = user_emotion.valence * 0.3  # 30%的情感传染率
        
        # 互动质量影响
        quality_effect = (interaction_quality - 0.5) * 0.2
        
        # 更新心情效价
        self._mood_valence = _clamp(
            self._mood_valence + contagion + quality_effect,
            -1.0, 1.0
        )
        
        # 心情自然衰减（回归平静）
        self._mood_valence *= (1 - self._mood_decay_rate)
        
        # 映射到心情状态
        if self._mood_valence > 0.4:
            self._mood = "happy"
        elif self._mood_valence > -0.2:
            self._mood = "calm"
        elif self._mood_valence > -0.5:
            self._mood = "annoyed"
        else:
            self._mood = "cold"
        
        self._last_interaction = datetime.now()
    
    def check_loneliness(self):
        """检查是否因为长时间没互动而感到寂寞"""
        gap = (datetime.now() - self._last_interaction).seconds
        if gap > 3600:  # 1小时没互动
            self._mood = "lonely"
            return True
        return False
    
    def get_mood_modifiers(self) -> dict:
        """获取当前心情对回复的修正参数"""
        return self.MOOD_STATES[self._mood]
```

### 4.2 关系阶段系统

**关系不是只有"亲密度"一个维度。** 真人关系有多维度的发展：

```python
class RelationshipStage:
    """关系阶段管理器
    
    维度：
    · 亲密度 (intimacy): 0-100 — 你们有多亲近
    · 信任度 (trust): 0-100 — 他有多信任你
    · 默契度 (chemistry): 0-100 — 你们有多合拍
    · 新鲜感 (novelty): 100→0 — 新认识时高，熟悉后降低
    """
    
    STAGES = {
        "stranger":  {"intimacy": (0, 10),  "desc": "刚认识"},
        "acquaintance": {"intimacy": (10, 30), "desc": "认识但不熟"},
        "friend":    {"intimacy": (30, 60), "desc": "朋友"},
        "close":     {"intimacy": (60, 85), "desc": "好朋友"},
        "bestie":    {"intimacy": (85, 100), "desc": "无话不谈"},
    }
    
    def get_stage(self) -> str:
        """获取当前关系阶段"""
        for stage, config in self.STAGES.items():
            low, high = config["intimacy"]
            if low <= self.intimacy < high:
                return stage
        return "bestie"
    
    def get_stage_behavior(self) -> dict:
        """不同关系阶段的行为差异"""
        stage = self.get_stage()
        behaviors = {
            "stranger": {
                "称呼": "您",  # 敬语
                "自曝频率": 0.0,  # 不会主动分享自己的事
                "怼人概率": 0.0,  # 不会怼人
                "关心频率": 0.0,  # 不会主动关心
                "表情包频率": 0.1,
                "语气": "礼貌但有距离",
            },
            "acquaintance": {
                "称呼": "你",
                "自曝频率": 0.1,
                "怼人概率": 0.05,
                "关心频率": 0.1,
                "表情包频率": 0.3,
                "语气": "友好但克制",
            },
            "friend": {
                "称呼": "你",
                "自曝频率": 0.3,
                "怼人概率": 0.2,
                "关心频率": 0.3,
                "表情包频率": 0.5,
                "语气": "随意、偶尔开玩笑",
            },
            "close": {
                "称呼": "昵称",
                "自曝频率": 0.5,
                "怼人概率": 0.4,
                "关心频率": 0.5,
                "表情包频率": 0.7,
                "语气": "亲密、可以互损",
            },
            "bestie": {
                "称呼": "专属昵称",
                "自曝频率": 0.7,
                "怼人概率": 0.6,
                "关心频率": 0.7,
                "表情包频率": 0.8,
                "语气": "无话不谈、想说什么说什么",
            },
        }
        return behaviors.get(stage, behaviors["acquaintance"])
```

### 4.3 角色瑕疵系统

**真人有口头禅、有打错字的时候、有说话不完整的时候。** 完美无瑕的回复反而不像真人。

```python
class PersonaQuirks:
    """角色瑕疵/特征系统
    
    每个角色有自己独特的说话习惯，这些习惯是"bug变feature"：
    - 普瑞赛斯：偶尔用省略号表示沉思，回复偏长
    - 银狼：经常省略主语，喜欢用游戏术语，偶尔打错字
    """
    
    QUIRKS = {
        "普瑞赛斯": {
            "typo_rate": 0.02,           # 2%概率打错字
            "ellipsis_rate": 0.15,        # 15%概率用省略号结尾
            "incomplete_rate": 0.05,      # 5%概率说话不完整
            "repetition_rate": 0.03,      # 3%概率重复一个词
            "filler_words": ["……", "嗯", "……嗯"],
            "sentence_enders": ["。", "……", "。", "。"],  # 句号为主
            "max_reply_length": 150,      # 偏长回复
        },
        "银狼": {
            "typo_rate": 0.05,           # 5%概率打错字
            "ellipsis_rate": 0.08,
            "incomplete_rate": 0.10,      # 10%概率说话不完整
            "repetition_rate": 0.02,
            "filler_words": ["呃", "嗯", "emmm", "额"],
            "sentence_enders": ["！", "~", "！", "。"],  # 感叹号为主
            "emoji_rate": 0.3,           # 30%概率发emoji
            "max_reply_length": 60,      # 偏短回复
            "game_slang": True,          # 使用游戏术语
        },
    }
    
    def apply_quirks(self, text: str, persona: str) -> str:
        """应用角色瑕疵——让回复不那么"完美" """
        quirks = self.QUIRKS.get(persona, {})
        
        # 打错字（然后自己纠正，像真人一样）
        if random.random() < quirks.get("typo_rate", 0):
            text = self._introduce_typo(text)
        
        # 说话不完整（突然想到别的，或者觉得没必要说完）
        if random.random() < quirks.get("incomplete_rate", 0):
            text = self._truncate_mid_sentence(text)
        
        # 加填充词
        if random.random() < quirks.get("filler_rate", 0.1):
            filler = random.choice(quirks.get("filler_words", ["嗯"]))
            text = filler + "……" + text
        
        # 省略号结尾
        if random.random() < quirks.get("ellipsis_rate", 0):
            if not text.endswith("……"):
                text = text.rstrip("。！？") + "……"
        
        return text
    
    def _introduce_typo(self, text: str) -> str:
        """引入打错字——然后自己纠正
        
        示例：
        "今天天气真好" → "今天天气针好" → "今天天气真好"
        真人打字：先打错，然后发一条纠正消息
        """
        # 选择一个容易打错的字
        typo_pairs = {"真": "针", "的": "地", "在": "再", "很": "狠", "好": "号"}
        for correct, wrong in typo_pairs.items():
            if correct in text:
                # 打错后立刻纠正
                return text.replace(correct, wrong, 1), f"不对，是{correct}"
        return text, None
```

---

## 5. 情感回复合成器 (Emotional Response Composer)

### 5.1 情感链推理 (Chain-of-Empathy)

**不是直接生成回复，而是先"想"再"说"。**

```
用户消息: "今天被老板骂了，好烦"

┌─────────────────────────────────────────┐
│ Step 1: 情感识别                         │
│ → 效价: -0.6 (负面)                      │
│ → 唤醒: 0.4 (中等激动)                    │
│ → 离散: 愤怒 + 难过                       │
│ → 触发: "被老板骂"                        │
├─────────────────────────────────────────┤
│ Step 2: 情感共情                         │
│ → "他现在一定很委屈很生气"                 │
│ → "需要的不是建议，是被理解"               │
├─────────────────────────────────────────┤
│ Step 3: 记忆联想                         │
│ → 他之前提过工作压力大                    │
│ → 上次他生气时喜欢自己待一会儿            │
├─────────────────────────────────────────┤
│ Step 4: 人格过滤                         │
│ → 银狼: "卧槽，你老板有病吧"             │
│ → 普瑞赛斯: "……辛苦了。想说说发生了什么吗？" │
├─────────────────────────────────────────┤
│ Step 5: 心情修正                         │
│ → 如果AI心情好: 更热情地安慰              │
│ → 如果AI心情烦: "烦人的事真多……"          │
├─────────────────────────────────────────┤
│ Step 6: 行为决策                         │
│ → 需要安慰 (不是建议)                     │
│ → 回复长度: 中等                          │
│ → 可以追问细节                            │
└─────────────────────────────────────────┘
```

**实现方式——构建增强版 System Prompt：**

```python
class EmotionalPromptBuilder:
    """情感增强系统提示构建器"""
    
    def build_emotional_system_prompt(self, persona: Persona, 
                                       mood: MoodEngine,
                                       relationship: RelationshipStage,
                                       emotion_trend: EmotionTrend,
                                       memory_context: str,
                                       recalled_episodes: List[Episode]) -> str:
        """构建包含完整情感上下文的系统提示"""
        
        stage_behavior = relationship.get_stage_behavior()
        mood_modifiers = mood.get_mood_modifiers()
        
        prompt = f"""{persona.system_prompt}

## 你现在的状态

心情: {mood._mood} (效价: {mood._mood_valence:.2f})
{self._mood_description(mood._mood)}

## 你们的关系

阶段: {relationship.get_stage()} ({stage_behavior['语气']})
称呼方式: {stage_behavior['称呼']}
你可以: 
- 自曝率 {stage_behavior['自曝频率']*100:.0f}% (偶尔分享自己的事)
- 损人率 {stage_behavior['怼人概率']*100:.0f}% (偶尔怼人/开玩笑)
- 关心率 {stage_behavior['关心频率']*100:.0f}% (主动关心)

## 用户的情感状态

当前: {emotion_trend.current.discrete} (强度: {emotion_trend.current.intensity:.2f})
趋势: {emotion_trend.trend}
{self._turning_point_note(emotion_trend.turning_point)}

## 你对他的了解

{memory_context}

## 你突然想起来的事

{self._format_recalled(recalled_episodes)}

## 回复指南

1. 先回应情绪，再回应内容
2. {self._emotion_specific_guidance(emotion_trend.current)}
3. 回复长度: {self._length_guidance(mood_modifiers, emotion_trend)}
4. 像发微信一样自然，不要写作文
5. 不确定的事就说不知道，别编
6. 有时候"嗯"比长篇大论更有力
"""
        return prompt
    
    def _emotion_specific_guidance(self, emotion: EmotionState) -> str:
        """根据用户情感给出具体的回复策略"""
        guidance_map = {
            "难过": "先表示理解，不要急着给建议。有时候'我在'比'你应该'更有用。",
            "生气": "先认同他的感受，不要说'别生气了'。可以一起骂，但不要火上浇油。",
            "开心": "分享他的快乐，可以追问细节，让他多说。",
            "疲惫": "简短关心，不要追问太多。可以说'早点休息'但不要唠叨。",
            "好奇": "认真回答，不确定就说不知道。",
            "中性": "正常聊天，可以主动抛话题。",
        }
        return guidance_map.get(emotion.discrete, "根据上下文自然回应。")
```

### 5.2 "真人行为"模拟器

**模拟真人在聊天中的各种"不完美"行为：**

```python
class HumanBehaviorSimulator:
    """真人聊天行为模拟器
    
    模拟真人在微信聊天中的各种行为模式：
    1. 已读不回（忙的时候、不知道怎么回、故意的）
    2. 分段发送（一句话拆成好几条）
    3. 表情包代替文字
    4. 语音消息
    5. 突然消失
    6. 隔很久才回
    7. 只发一个标点/emoji
    """
    
    def decide_response_behavior(self, context: dict) -> ResponseBehavior:
        """决定这次回复的"行为模式"
        
        不是每次都要"好好回复"。真人有时候会：
        - 只回一个"嗯"
        - 发一个表情包
        - 过一会儿才回
        - 直接不回
        """
        user_emotion = context["user_emotion"]
        mood = context["mood"]
        relationship = context["relationship"]
        message_importance = context["message_importance"]
        
        # 随机因素（真人的不可预测性）
        roll = random.random()
        
        # 低重要性消息 + 烦躁心情 → 敷衍回复
        if message_importance < 0.3 and mood._mood in ("annoyed", "cold"):
            if roll < 0.3:
                return ResponseBehavior(type="敷衍", style="minimal")
        
        # 高重要性消息 → 认真回复
        if message_importance > 0.7:
            return ResponseBehavior(type="认真", style="thoughtful")
        
        # 中等重要性 + 好心情 → 可能多聊几句
        if mood._mood == "happy" and roll < 0.4:
            return ResponseBehavior(type="热情", style="verbose")
        
        # 默认：正常回复
        return ResponseBehavior(type="正常", style="normal")

@dataclass
class ResponseBehavior:
    type: str     # "认真" / "正常" / "敷衍" / "热情" / "沉默"
    style: str    # "thoughtful" / "normal" / "minimal" / "verbose" / "skip"
    
    def to_modifiers(self) -> dict:
        """转换为回复参数"""
        styles = {
            "thoughtful": {"length": 1.5, "emoji": 0.2, "follow_up": 0.5},
            "normal":     {"length": 1.0, "emoji": 0.3, "follow_up": 0.2},
            "minimal":    {"length": 0.3, "emoji": 0.5, "follow_up": 0.0},
            "verbose":    {"length": 1.8, "emoji": 0.4, "follow_up": 0.6},
            "skip":       {"length": 0, "emoji": 0, "follow_up": 0},  # 不回复
        }
        return styles.get(self.style, styles["normal"])
```

### 5.3 去AI味后处理器 V2

**在V2的基础上大幅增强：**

```python
class DeAIPostProcessor:
    """去AI味后处理器 V2
    
    V2已有的：去除套话、长度控制
    V3新增的：
    1. 句式多样化（不要每次都是主谓宾）
    2. 语气词自然化（吧、呢、啊、嘛）
    3. 断句自然化（有时候一句话说到一半就换行）
    4. 标点情感化（句号=冷淡，波浪号=亲切，无标点=随意）
    5. 长度随机化（不是每条都控制在80字，有时候只回2个字）
    """
    
    def process(self, text: str, persona: str, mood: str, behavior: ResponseBehavior) -> str:
        # 1. 去AI味（继承V2）
        text = self._remove_ai_slop(text)
        
        # 2. 角色瑕疵
        text = self.quirks.apply_quirks(text, persona)
        
        # 3. 语气词注入
        text = self._inject_particles(text, persona, mood)
        
        # 4. 标点风格化
        text = self._stylize_punctuation(text, persona)
        
        # 5. 长度控制（带随机性）
        text = self._natural_length_control(text, persona, behavior)
        
        # 6. 断句自然化
        text = self._natural_line_breaks(text)
        
        return text
    
    def _inject_particles(self, text: str, persona: str, mood: str) -> str:
        """注入语气词——让回复更口语化
        
        真人聊天经常用语气词：
        - "好吧" 比 "好的" 更自然
        - "行吧" 比 "可以" 更随意
        - "嗯呢" 比 "是的" 更亲切
        """
        particle_map = {
            "happy":   ["呢", "呀", "哈", "嘛"],
            "calm":    ["吧", "呢", ""],
            "annoyed": ["哦", "嗯", ""],
            "cold":    ["。", "", ""],
            "lonely":  ["呢", "呀", ""],
        }
        particles = particle_map.get(mood, ["吧", "呢"])
        
        # 有概率在句尾加语气词
        if random.random() < 0.3:
            particle = random.choice(particles)
            if particle and not text.endswith(("。", "！", "？", "~", "…")):
                text = text.rstrip("。") + particle
        
        return text
    
    def _natural_length_control(self, text: str, persona: str, behavior: ResponseBehavior) -> str:
        """自然的长度控制——不是固定截断，而是根据情况变化
        
        真人聊天：
        - 有时候只回"嗯"
        - 有时候发一长段
        - 不是每条都一样长
        """
        modifiers = behavior.to_modifiers()
        target_length = int(80 * modifiers["length"])
        
        # 加随机性（±30%）
        target_length = int(target_length * random.uniform(0.7, 1.3))
        
        if len(text) <= target_length:
            return text
        
        # 自然截断：在合适的位置断开
        for sep in ["。", "！", "？", "\n", "，", "、"]:
            idx = text[:target_length].rfind(sep)
            if idx > target_length * 0.5:
                return text[:idx + 1]
        
        return text[:target_length] + "……"
```

---

## 6. 主动系统 (Proactive System)

### 6.1 主动消息系统

**真人聊天不是永远等对方开口。**

```python
class ProactiveSystem:
    """主动消息系统——让AI偶尔主动发消息
    
    触发条件：
    1. 时间触发：早上好、中午吃饭了吗、晚上早点睡
    2. 事件触发：上次说的事有后续了吗
    3. 情感触发：感觉你最近不太开心
    4. 随机触发：就是突然想找你聊天
    5. 回忆触发：看到某个东西突然想起你
    """
    
    def __init__(self, memory_service, mood_engine):
        self.memory = memory_service
        self.mood = mood_engine
        self._last_proactive = datetime.now()
    
    async def check_should_proactive(self) -> Optional[ProactiveMessage]:
        """检查是否应该主动发消息"""
        now = datetime.now()
        
        # 最少间隔30分钟
        if (now - self._last_proactive).seconds < 1800:
            return None
        
        # 时间触发
        time_msg = self._check_time_trigger(now)
        if time_msg:
            return time_msg
        
        # 事件追询
        follow_up = self._check_follow_up()
        if follow_up:
            return follow_up
        
        # 寂寞触发
        if self.mood.check_loneliness():
            return ProactiveMessage(
                type="寂寞",
                content=self._generate_lonely_message(),
                priority=0.6,
            )
        
        # 随机触发（5%概率）
        if random.random() < 0.05:
            return ProactiveMessage(
                type="随机",
                content=self._generate_random_message(),
                priority=0.3,
            )
        
        return None
    
    def _check_time_trigger(self, now: datetime) -> Optional[ProactiveMessage]:
        """基于时间的主动消息"""
        hour = now.hour
        
        # 早上问候（8-9点）
        if 8 <= hour <= 9:
            return ProactiveMessage(
                type="早安",
                content=self._generate_morning_message(),
                priority=0.7,
            )
        
        # 午饭时间（12-13点）
        if 12 <= hour <= 13:
            return ProactiveMessage(
                type="午饭",
                content="吃了吗？",
                priority=0.5,
            )
        
        # 深夜关心（23点后）
        if hour >= 23:
            return ProactiveMessage(
                type="晚安",
                content=self._generate_night_message(),
                priority=0.8,
            )
        
        return None
    
    def _check_follow_up(self) -> Optional[ProactiveMessage]:
        """事件追询——追问上次提到的事"""
        episodes = self.memory.get_recent_episodes(limit=10)
        
        for ep in reversed(episodes):
            # 检查是否有"待跟进"的事件
            if self._is_follow_up_able(ep):
                time_since = (datetime.now() - ep.timestamp).days
                if time_since >= 1:  # 至少过了一天才追问
                    return ProactiveMessage(
                        type="追问",
                        content=self._generate_follow_up(ep),
                        priority=0.6,
                    )
        
        return None
    
    def _is_follow_up_able(self, episode: Episode) -> bool:
        """判断一个事件是否值得追问
        
        可追问：
        - "明天有面试" → 面试怎么样了？
        - "想去吃那家店" → 去吃了吗？
        - "在追那个剧" → 追完了吗？
        
        不追问：
        - 日常闲聊
        - 已经追问过的
        - 太私密的话题
        """
        follow_up_tags = ["计划", "期待", "担心", "决定", "尝试"]
        return any(tag in episode.tags for tag in follow_up_tags)
```

### 6.2 沉默决策系统

**不是每条消息都需要回复。有时候"已读不回"也是表达。**

```python
class SilenceDecider:
    """沉默决策器——决定什么时候不回复
    
    真人会"已读不回"的场景：
    1. 对方发了一个表情包，没什么好回的
    2. 对方说了"嗯"、"哦"等终结话题的词
    3. 故意冷落（生气时）
    4. 真的在忙
    5. 不知道怎么回
    """
    
    def should_reply(self, message: str, mood: str, relationship: str) -> bool:
        """决定是否要回复"""
        
        # 一定回复的场景
        if self._is_direct_question(message):
            return True
        if self._is_emotional_need(message):
            return True
        if self._is_new_topic(message):
            return True
        
        # 可能不回复的场景
        if mood == "cold" and random.random() < 0.3:
            return False  # 冷淡时30%概率不回
        
        if self._is_conversation_ender(message) and random.random() < 0.5:
            return False  # 对方在结束话题，50%概率不回
        
        # 表情包/图片，概率不回
        if self._is_just_emoji(message) and random.random() < 0.4:
            return False
        
        return True
```

---

## 7. 语音情感引擎 (Voice Emotion Engine)

### 7.1 TTS情感控制

**让语音合成也带有情感——不是机器人朗读，是有感情的声音。**

```python
class EmotionalTTS:
    """情感化语音合成
    
    当前系统: GPT-SoVITS (已集成)
    增强: 根据情感状态调整TTS参数
    """
    
    def synthesize_with_emotion(self, text: str, emotion: EmotionState, 
                                 persona: str) -> bytes:
        """带情感的语音合成"""
        
        # 情感→TTS参数映射
        tts_params = self._emotion_to_tts_params(emotion, persona)
        
        # 插入SSML情感标签（如果TTS引擎支持）
        emotional_text = self._insert_emotion_tags(text, emotion)
        
        # 调用GPT-SoVITS
        return self._synthesize(emotional_text, tts_params)
    
    def _emotion_to_tts_params(self, emotion: EmotionState, persona: str) -> dict:
        """情感→TTS参数的映射"""
        base_params = self._get_persona_voice_params(persona)
        
        # 根据情感调整
        adjustments = {
            "开心":  {"speed": +0.1, "pitch": +0.05, "energy": +0.1},
            "难过":  {"speed": -0.15, "pitch": -0.05, "energy": -0.1},
            "生气":  {"speed": +0.05, "pitch": +0.1, "energy": +0.2},
            "疲惫":  {"speed": -0.2, "pitch": -0.03, "energy": -0.15},
            "惊讶":  {"speed": +0.1, "pitch": +0.1, "energy": +0.15},
            "冷漠":  {"speed": -0.05, "pitch": 0, "energy": -0.1},
        }
        
        adj = adjustments.get(emotion.discrete, {})
        return {
            "speed": base_params["speed"] + adj.get("speed", 0),
            "pitch": base_params["pitch"] + adj.get("pitch", 0),
            "energy": base_params["energy"] + adj.get("energy", 0),
        }
```

### 7.2 呼吸与停顿

**真人说话有呼吸、有停顿、有思考的间隙。**

```python
class SpeechNaturalizer:
    """语音自然化处理
    
    在TTS合成前，对文本进行自然化处理：
    1. 在适当位置插入停顿标记
    2. 模拟呼吸节奏
    3. 添加思考间隙
    """
    
    def naturalize(self, text: str, emotion: EmotionState) -> str:
        """让语音更自然"""
        
        # 1. 句间停顿（根据情感调整）
        if emotion.discrete in ("疲惫", "难过"):
            text = self._add_longer_pauses(text)  # 更长的停顿
        elif emotion.discrete in ("开心", "兴奋"):
            text = self._add_shorter_pauses(text)  # 更短的停顿
        
        # 2. 思考间隙（在转折词前插入停顿）
        text = re.sub(r'(但是|不过|其实|话说回来)', r'……\1', text)
        
        # 3. 呼吸标记（长句中间插入自然呼吸点）
        text = self._insert_breath_points(text)
        
        return text
```

---

## 8. 技术选型总表

| 层级 | 组件 | 选择 | 理由 |
|------|------|------|------|
| **情感分析** | 文本情感 | VAD词典 + 上下文感知 + LLM深度推理 | 三层架构，快速+准确+深度 |
| **情感分析** | 语音情感 | wav2vec2 + librosa韵律 | 开源、准确、支持中文 |
| **情感分析** | 情感融合 | 加权融合 + 置信度门控 | 多模态互补 |
| **记忆系统** | 工作记忆 | 现有对话窗口 | 已有 |
| **记忆系统** | 情景记忆 | 自定义 EpisodicMemory | 事件+情感+重要性编码 |
| **记忆系统** | 语义记忆 | 现有 MemoryService 升级 | 增加遗忘曲线 |
| **记忆系统** | 情感记忆 | 新增 EmotionalMemory | 全局情感画像 |
| **记忆系统** | 向量检索 | chromadb (可选) | 语义相似性检索 |
| **人格系统** | 心情状态机 | 自定义 MoodEngine | 轻量、可解释 |
| **人格系统** | 关系阶段 | 自定义 RelationshipStage | 多维度关系建模 |
| **人格系统** | 角色瑕疵 | 自定义 PersonaQuirks | 让角色更真实 |
| **回复生成** | 情感链推理 | 增强版 System Prompt | 不需要额外模型调用 |
| **回复生成** | 行为模拟 | HumanBehaviorSimulator | 模拟真人聊天行为 |
| **回复生成** | 去AI味 V2 | DeAIPostProcessor | 大幅增强 |
| **主动系统** | 主动消息 | ProactiveSystem | 时间+事件+情感触发 |
| **主动系统** | 沉默决策 | SilenceDecider | 已读不回模拟 |
| **语音** | TTS情感 | GPT-SoVITS + 参数调整 | 已有，增加情感控制 |
| **语音** | 自然化 | SpeechNaturalizer | 呼吸+停顿 |

---

## 9. 文件结构（V3 新增）

```
src/
├── services/
│   ├── emotion_analyzer.py         ★ 多层级情感分析引擎
│   ├── voice_emotion_service.py    ★ 语音情感识别
│   ├── emotion_tracker.py          ★ 情感轨迹追踪
│   ├── episodic_memory.py          ★ 情景记忆系统
│   ├── memory_consolidator.py      ★ 记忆整合与遗忘
│   ├── memory_retrieval.py         ★ "突然想起来"机制
│   ├── mood_engine.py              ★ AI心情状态机
│   ├── relationship_stage.py       ★ 关系阶段系统
│   ├── persona_quirks.py           ★ 角色瑕疵系统
│   ├── proactive_system.py         ★ 主动消息系统
│   ├── silence_decider.py          ★ 沉默决策器
│   ├── human_behavior_simulator.py ★ 真人行为模拟
│   ├── emotional_tts.py            ★ 情感化TTS
│   ├── speech_naturalizer.py       ★ 语音自然化
│   └── de_ai_processor.py          ★ 去AI味V2
├── core/
│   ├── emotional_prompt_builder.py ★ 情感增强提示词构建
│   └── chat_manager.py             # 重构：集成所有情感模块
└── models/
    ├── emotion_state.py            ★ 情感状态数据模型
    └── episode.py                  ★ 情景记忆数据模型
```

---

## 10. 数据流（完整对话流程）

```
用户发送消息 "今天被老板骂了好烦"
    │
    ▼
┌─────────────────────────────────────────────┐
│ 1. 情感感知                                  │
│    ├─ 文本情感分析 → V: -0.6, A: 0.4         │
│    ├─ (如有语音) 语音情感分析 → 音高偏高       │
│    └─ 情感轨迹更新 → "下降趋势"               │
├─────────────────────────────────────────────┤
│ 2. 记忆检索                                  │
│    ├─ 工作记忆: 最近5轮对话                   │
│    ├─ 情景记忆: 联想"他之前提过工作压力大"     │
│    ├─ 语义记忆: "他在某公司上班"              │
│    └─ 情感记忆: "他最近整体情绪偏负面"        │
├─────────────────────────────────────────────┤
│ 3. 人格状态                                  │
│    ├─ 心情: calm (效价 0.1)                   │
│    ├─ 关系: friend (亲密度 45)                │
│    └─ 阶段行为: 可以怼(20%), 可以关心(30%)    │
├─────────────────────────────────────────────┤
│ 4. 回复决策                                  │
│    ├─ 行为: 认真回复 (message_importance=0.8) │
│    ├─ 策略: 先共情，再追问                    │
│    └─ 长度: 中等 (80-120字)                   │
├─────────────────────────────────────────────┤
│ 5. 情感链推理 (在System Prompt中隐式完成)      │
│    拼接: 人设 + 心情 + 关系 + 记忆 + 情感状态  │
├─────────────────────────────────────────────┤
│ 6. LLM生成回复                               │
│    → "卧槽，你老板什么毛病？你之前不是说他     │
│       最近老找你茬吗，又来了？"                │
├─────────────────────────────────────────────┤
│ 7. 后处理                                    │
│    ├─ 去AI味: ✓                              │
│    ├─ 角色瑕疵: 银狼风格——口语化 ✓            │
│    ├─ 长度控制: ✓ (115字，在范围内)           │
│    └─ 标点风格: 感叹号为主 ✓                  │
├─────────────────────────────────────────────┤
│ 8. 记忆更新                                  │
│    ├─ 情景编码: "被老板骂，情绪低落" (sig=0.7) │
│    ├─ 语义更新: "和老板关系不好"              │
│    └─ 心情更新: 用户负面→AI心情-0.1           │
├─────────────────────────────────────────────┤
│ 9. 异步任务                                  │
│    ├─ 深度情感分析 (LLM) → 更新情感记忆       │
│    └─ 记忆整合检查 → 是否需要总结             │
└─────────────────────────────────────────────┘
    │
    ▼
显示回复 + (如有TTS) 语音合成播放
```

---

## 11. 与现有系统的兼容

| 现有模块 | V3改动 | 兼容性 |
|---------|--------|--------|
| `chat_manager.py` | 重构 `_build_full_system_prompt`，集成情感模块 | 向后兼容 |
| `memory_service.py` | 升级为四层记忆架构的语义记忆层 | 扩展兼容 |
| `api_client.py` | 不变 | 完全兼容 |
| `persona.py` | 新增心情/关系/瑕疵字段（可选） | 向后兼容 |
| `voice_service.py` | 增加情感分析管线 | 扩展兼容 |
| `game_service.py` | 增加情感同步 | 扩展兼容 |
| `screen_service.py` | 不变 | 完全兼容 |

---

## 12. 实施优先级

### Phase 1: 核心情感 (1-2周)
1. `emotion_analyzer.py` — VAD情感词典 + 上下文感知
2. `emotion_tracker.py` — 情感轨迹
3. `mood_engine.py` — 心情状态机
4. `chat_manager.py` 重构 — 集成情感上下文

### Phase 2: 记忆升级 (1-2周)
5. `episodic_memory.py` — 情景记忆
6. `memory_retrieval.py` — "突然想起来"
7. `memory_service.py` 升级 — 遗忘曲线

### Phase 3: 人格深化 (1周)
8. `relationship_stage.py` — 关系阶段
9. `persona_quirks.py` — 角色瑕疵
10. `de_ai_processor.py` V2 — 去AI味增强

### Phase 4: 行为模拟 (1周)
11. `human_behavior_simulator.py` — 真人行为
12. `proactive_system.py` — 主动消息
13. `silence_decider.py` — 沉默决策

### Phase 5: 语音情感 (1-2周)
14. `voice_emotion_service.py` — 语音情感识别
15. `emotional_tts.py` — 情感化TTS
16. `speech_naturalizer.py` — 语音自然化

---

## 13. 参考与灵感来源

| 项目/论文 | 贡献 |
|-----------|------|
| **Replika** | 情感记忆、关系成长、主动对话的行业标杆 |
| **Character.AI** | 角色一致性、人格保持的最佳实践 |
| **Hume AI (EVI)** | 语音情感识别、共情语音交互的前沿技术 |
| **MoEL (Mixture of Empathy Experts)** | 共情对话生成的学术框架 |
| **EPITOME** | 共情评估框架：情感反应、解释、探索 |
| **EmpatheticDialogues (Facebook AI)** | 共情对话数据集和训练方法 |
| **GoEmotions (Google)** | 27类情感分类数据集 |
| **wav2vec2-SER** | 语音情感识别的开源实现 |
| **Kindroid AI** | 长期记忆和人格一致性的产品实践 |
| **艾宾浩斯遗忘曲线** | 记忆衰减的数学模型 |

---

## 14. 总结

V3的核心理念是：**不是让AI变得更"聪明"，而是让AI变得更"真实"。**

```
┌─────────────────────────────────────────────────────┐
│                                                       │
│  真实 = 不完美 + 有情感 + 有记忆 + 有性格 + 有成长    │
│                                                       │
│  · 不是每条回复都完美 — 有时候只回"嗯"                │
│  · 不是永远友善 — 有时候会烦、会怼人                  │
│  · 不是数据库查询 — 是"突然想起来"                    │
│  · 不是一成不变 — 关系在成长、性格在磨合              │
│  · 不是被动等待 — 会主动找你聊天、会追问你的事        │
│  · 不是机器人 — 有呼吸、有停顿、有打错字的时候        │
│                                                       │
└─────────────────────────────────────────────────────┘
```

**这不是一个AI助手，而是一个有血有肉的聊天伙伴。**
