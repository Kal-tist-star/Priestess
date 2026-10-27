"""关系阶段系统 — 5阶段 + 四维度 + 行为参数

关系不是只有"亲密度"一个维度。真人关系有多维度的发展：
- 亲密度 (intimacy): 0-100 — 你们有多亲近
- 信任度 (trust): 0-100 — 他有多信任你
- 默契度 (chemistry): 0-100 — 你们有多合拍
- 新鲜感 (novelty): 100→0 — 新认识时高，熟悉后降低

每个阶段有不同的行为模式：
- 称呼方式（您/你/昵称）
- 怼人概率
- 关心频率
- 自曝率（分享自己的事）
- 表情包频率
"""

import json
from datetime import datetime
from ..utils.path_utils import data_root
from ..utils.contact_ids import persona_scoped_path


# 阶段定义
STAGES = {
    "stranger": {
        "intimacy_range": (0, 10),
        "desc": "刚认识",
        "称呼": "你",
        "自曝频率": 0.0,
        "怼人概率": 0.0,
        "关心频率": 0.0,
        "表情包频率": 0.1,
        "语气": "礼貌但有距离",
    },
    "acquaintance": {
        "intimacy_range": (10, 30),
        "desc": "认识但不熟",
        "称呼": "你",
        "自曝频率": 0.1,
        "怼人概率": 0.05,
        "关心频率": 0.1,
        "表情包频率": 0.3,
        "语气": "友好但克制",
    },
    "friend": {
        "intimacy_range": (30, 60),
        "desc": "朋友",
        "称呼": "你",
        "自曝频率": 0.3,
        "怼人概率": 0.2,
        "关心频率": 0.3,
        "表情包频率": 0.5,
        "语气": "随意、偶尔开玩笑",
    },
    "close": {
        "intimacy_range": (60, 85),
        "desc": "好朋友",
        "称呼": "昵称",
        "自曝频率": 0.5,
        "怼人概率": 0.4,
        "关心频率": 0.5,
        "表情包频率": 0.7,
        "语气": "亲密、可以互损",
    },
    "bestie": {
        "intimacy_range": (85, 101),
        "desc": "无话不谈",
        "称呼": "专属昵称",
        "自曝频率": 0.7,
        "怼人概率": 0.6,
        "关心频率": 0.7,
        "表情包频率": 0.8,
        "语气": "无话不谈、想说什么说什么",
    },
}


class RelationshipStage:
    """关系阶段管理器

    用法：
        rel = RelationshipStage("银狼")
        print(rel.get_stage())       # "friend"
        print(rel.get_behavior())    # {"称呼": "你", ...}
        rel.add_intimacy(2.5)        # 积累亲密度
    """

    def __init__(self, persona: str, contact_id: str = None):
        """Args:
            persona: 人设名
            contact_id: 联系人 id（B1 P1）。**None 或 `owner:<persona>` 时
                落到今天的老文件名**（`{persona}_relationship.json`），
                老数据不迁移；其他联系人用 `{persona}_relationship_qq_12345.json`。
        """
        self._persona = persona
        self._contact_id = contact_id
        self._intimacy: float = 0.0     # 0-100
        self._trust: float = 0.0        # 0-100
        self._chemistry: float = 0.0    # 0-100
        self._novelty: float = 80.0     # 100→0
        # 主人（含 None）→ 老文件名, 逐字节与 P1 之前相同（G-12 钉死）
        self._persistence_path = data_root() / "memories" / persona_scoped_path(
            "{persona}_relationship{suffix}.json", persona, contact_id)
        self._load()

    @property
    def intimacy(self) -> float:
        return self._intimacy

    @property
    def trust(self) -> float:
        return self._trust

    @property
    def chemistry(self) -> float:
        return self._chemistry

    def get_stage(self) -> str:
        """获取当前关系阶段"""
        for stage, config in STAGES.items():
            low, high = config["intimacy_range"]
            if low <= self._intimacy < high:
                return stage
        return "bestie"

    def get_behavior(self) -> dict:
        """获取当前阶段的行为参数"""
        stage = self.get_stage()
        return STAGES.get(stage, STAGES["acquaintance"])

    def add_intimacy(self, amount: float):
        """增加亲密度

        来源：
        - 正常对话: 0.3-0.5
        - 深度分享: 1.0-2.0
        - 长时间聊天: 0.5-1.0
        - 情感支持: 1.0-3.0
        """
        old_stage = self.get_stage()
        self._intimacy = min(100.0, self._intimacy + amount)
        new_stage = self.get_stage()

        if old_stage != new_stage:
            print(f"[RelationshipStage] {self._persona}: 关系升级 {old_stage} → {new_stage}")

        self._save()

    def add_trust(self, amount: float):
        """增加信任度

        来源：
        - AI兑现承诺: +2
        - AI记住重要事情: +1
        - AI说错话/忘记: -1
        - AI道歉/承认错误: +1
        """
        self._trust = max(0.0, min(100.0, self._trust + amount))
        self._save()

    def add_chemistry(self, amount: float):
        """增加默契度

        来源：
        - AI猜对用户想说什么: +1
        - 接梗成功: +0.5
        - 话题投机: +0.3
        """
        self._chemistry = max(0.0, min(100.0, self._chemistry + amount))
        self._save()

    def decay_novelty(self):
        """新鲜感衰减（每次对话调用）"""
        if self._novelty > 0:
            self._novelty = max(0.0, self._novelty - 0.5)
            self._save()

    def describe_for_prompt(self, contact_name: str = None) -> str:
        """构建供system prompt使用的关系段落

        Args:
            contact_name: B1 P1。给值时标题写成「你和{name}的关系」，因为同一
                人设可能同时在跟多个人说话，光写"你们"分不清是谁。**不给时
                输出与 P1 之前逐字节相同**（G-11 快照会立刻发现漂移）。
        """
        stage = self.get_stage()
        behavior = self.get_behavior()
        stage_info = STAGES[stage]

        title = f"## 你和{contact_name}的关系" if contact_name else "## 你们的关系"
        parts = [
            title,
            f"阶段: {stage_info['desc']}（亲密度 {self._intimacy:.0f}/100）",
            f"信任度: {self._trust:.0f}/100，默契度: {self._chemistry:.0f}/100",
            f"语气: {behavior['语气']}",
        ]

        # 根据阶段给出具体行为指引
        if stage == "stranger":
            parts.append("你们刚认识，保持礼貌和距离。不要主动分享私事。")
        elif stage == "acquaintance":
            parts.append("你们正在熟悉中。偶尔可以开个小玩笑，但不要太放肆。")
        elif stage == "friend":
            parts.append("你们是朋友了。可以调侃、可以开玩笑、偶尔关心一下。")
        elif stage == "close":
            parts.append("你们关系很好。可以互损、可以分享心事、会主动关心。")
        elif stage == "bestie":
            parts.append("你们无话不谈。想说什么说什么，不用客气，可以怼可以损可以撒娇。")

        # 怼人概率
        snark_pct = int(behavior["怼人概率"] * 100)
        if snark_pct > 0:
            parts.append(f"有{snark_pct}%概率会怼人/开玩笑。")

        # 自曝频率
        reveal_pct = int(behavior["自曝频率"] * 100)
        if reveal_pct > 0:
            parts.append(f"有{reveal_pct}%概率会主动分享自己的事。")

        # 关心频率
        care_pct = int(behavior["关心频率"] * 100)
        if care_pct > 0:
            parts.append(f"有{care_pct}%概率会主动关心对方。")

        # 表情包频率
        sticker_pct = int(behavior["表情包频率"] * 100)
        if sticker_pct > 0:
            parts.append(f"有{sticker_pct}%概率会发表情包。")

        return "\n".join(parts)

    def get_growth_hints(self, exchange_count: int) -> str:
        """获取关系成长提示（自然地体现在对话中）"""
        stage = self.get_stage()

        # 里程碑提示
        milestones = {
            10: "你们已经聊了10轮了，可以稍微放松一点拘束。",
            50: "你们已经聊了50轮了，关系应该比较熟了。",
            100: "你们已经聊了100轮了，应该是很好的朋友了。",
            200: "你们已经聊了200轮了，无话不谈的程度。",
        }

        if exchange_count in milestones:
            return milestones[exchange_count]

        return ""

    def _load(self):
        """从磁盘加载关系数据"""
        if not self._persistence_path.exists():
            return
        try:
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._intimacy = data.get("intimacy", 0.0)
            self._trust = data.get("trust", 0.0)
            self._chemistry = data.get("chemistry", 0.0)
            self._novelty = data.get("novelty", 80.0)
        except Exception:
            pass

    def _save(self):
        """保存关系数据到磁盘"""
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "intimacy": round(self._intimacy, 1),
                "trust": round(self._trust, 1),
                "chemistry": round(self._chemistry, 1),
                "novelty": round(self._novelty, 1),
                "updated": datetime.now().isoformat(),
            }
            with open(self._persistence_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass


def intimacy_of(persona: str, contact_id: str = None) -> float:
    """只读一个人的当前亲密度（0-100）。读坏/没文件 → 0.0。

    给主动私聊候选筛选用：`RelationshipStage` 构造会读盘，这里不写。
    """
    try:
        return float(RelationshipStage(persona, contact_id=contact_id).intimacy)
    except Exception:
        return 0.0
