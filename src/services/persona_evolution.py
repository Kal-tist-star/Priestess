"""AI人格进化日记 — 追踪人格如何随互动演变

记录内容：
  - 性格微调历史（关系阶段变化时记录）
  - 互动模式变化（从礼貌→随意→亲密）
  - 关键转折点（第一次怼人、第一次撒娇、第一次深度分享）
  - 进化报告

存储：data/memories/{persona}_evolution.json
"""

import json
from datetime import datetime
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)


class PersonaEvolution(SyncedJsonState):
    """AI人格进化追踪器

    落盘契约（2026-10-21 B 路线第三批）：`evolution_log` / `stage_history` /
    `interaction_stats` 都是"读旧 + 追加/累加 + 整份覆盖"。两个 ChatManager
    各持一份，不先刷新就写会互相抹掉对方记下的变化。
    """

    def __init__(self, persona: str):
        self._persona = persona
        self._path = data_root() / "memories" / f"{persona}_evolution.json"
        self._file_sig = None
        self._data = {
            "evolution_log": [],     # [{"time": str, "event": str, "detail": str}]
            "stage_history": [],     # [{"time": str, "from": str, "to": str}]
            "interaction_stats": {   # 互动模式统计
                "total_exchanges": 0,
                "snark_count": 0,      # 怼人次数
                "care_count": 0,       # 关心次数
                "share_count": 0,      # 自曝次数
                "comfort_count": 0,    # 安慰次数
                "long_replies": 0,     # 长回复次数
                "short_replies": 0,    # 短回复次数
            },
            "milestones": [],        # 人格进化里程碑
            "created_at": datetime.now().isoformat(),
        }
        self._load()
        self._note_signature()

    def record_stage_change(self, from_stage: str, to_stage: str):
        """记录关系阶段变化"""
        self._refresh()   # 写前同步
        self._data["stage_history"].append({
            "time": datetime.now().isoformat(),
            "from": from_stage,
            "to": to_stage,
        })

        # 记录进化事件
        stage_names = {
            "stranger": "陌生人",
            "acquaintance": "认识的人",
            "friend": "朋友",
            "close": "好朋友",
            "bestie": "无话不谈",
        }
        self._add_event(
            "关系升级",
            f"从{stage_names.get(from_stage, from_stage)}变为{stage_names.get(to_stage, to_stage)}"
        )

        # 检查人格进化里程碑
        self._check_personality_milestones(to_stage)

        self._save()

    def record_interaction(self, interaction_type: str, detail: str = ""):
        """记录互动模式

        Args:
            interaction_type: "snark" | "care" | "share" | "comfort" | "long" | "short"
            detail: 详情
        """
        self._refresh()   # 写前同步：否则会把对方刚累计的次数抹掉
        stats = self._data["interaction_stats"]
        stats["total_exchanges"] += 1

        if interaction_type == "snark":
            stats["snark_count"] += 1
        elif interaction_type == "care":
            stats["care_count"] += 1
        elif interaction_type == "share":
            stats["share_count"] += 1
        elif interaction_type == "comfort":
            stats["comfort_count"] += 1
        elif interaction_type == "long":
            stats["long_replies"] += 1
        elif interaction_type == "short":
            stats["short_replies"] += 1

        self._save()

    def get_evolution_report(self) -> str:
        """生成人格进化报告"""
        self._refresh()
        stats = self._data["interaction_stats"]
        total = stats["total_exchanges"]

        if total < 10:
            return "还在了解中，暂时没有足够的数据。"

        parts = [f"## {self._persona}的进化报告"]
        parts.append(f"共经历了 {total} 轮对话")

        # 互动模式
        if total > 0:
            snark_rate = stats["snark_count"] / total * 100
            care_rate = stats["care_count"] / total * 100
            share_rate = stats["share_count"] / total * 100

            if snark_rate > 20:
                parts.append(f"怼人频率 {snark_rate:.0f}% — 比较毒舌")
            elif snark_rate > 10:
                parts.append(f"怼人频率 {snark_rate:.0f}% — 偶尔调侃")

            if care_rate > 15:
                parts.append(f"关心频率 {care_rate:.0f}% — 很会照顾人")

            if share_rate > 10:
                parts.append(f"自曝频率 {share_rate:.0f}% — 愿意分享自己")

        # 关系阶段历史
        if self._data["stage_history"]:
            stages = [s["to"] for s in self._data["stage_history"]]
            if len(stages) > 1:
                parts.append(f"关系发展: {' → '.join(stages[-3:])}")

        # 里程碑
        if self._data["milestones"]:
            recent = self._data["milestones"][-3:]
            parts.append("最近的进化:")
            for ms in recent:
                parts.append(f"  - {ms['event']}")

        return "\n".join(parts)

    def get_prompt_text(self) -> str:
        """获取注入 prompt 的文本"""
        self._refresh()
        stats = self._data["interaction_stats"]
        total = stats["total_exchanges"]

        if total < 20:
            return ""

        parts = ["## 你的进化"]

        # 根据互动模式调整人设
        if total > 0:
            snark_rate = stats["snark_count"] / total
            care_rate = stats["care_count"] / total
            share_rate = stats["share_count"] / total

            if snark_rate > 0.15:
                parts.append("你和他已经很熟了，可以放心怼他")
            if care_rate > 0.1:
                parts.append("你很在意他，会主动关心")
            if share_rate > 0.08:
                parts.append("你愿意和他分享自己的事")

        return "\n".join(parts) if len(parts) > 1 else ""

    def _check_personality_milestones(self, stage: str):
        """检查人格进化里程碑"""
        stats = self._data["interaction_stats"]

        # 第一次怼人
        if stats["snark_count"] == 1 and "first_snark" not in [m["id"] for m in self._data["milestones"]]:
            self._add_milestone("first_snark", "第一次怼人", "开始放飞自我了")

        # 第一次自曝
        if stats["share_count"] == 1 and "first_share" not in [m["id"] for m in self._data["milestones"]]:
            self._add_milestone("first_share", "第一次分享自己", "开始信任对方了")

        # 关系阶段里程碑
        stage_milestones = {
            "friend": ("became_friend", "成为朋友", "不再只是认识的人"),
            "close": ("became_close", "成为好朋友", "可以互损了"),
            "bestie": ("became_bestie", "成为无话不谈", "完全信任了"),
        }
        if stage in stage_milestones:
            ms_id, name, desc = stage_milestones[stage]
            if ms_id not in [m["id"] for m in self._data["milestones"]]:
                self._add_milestone(ms_id, name, desc)

    def _add_event(self, event: str, detail: str):
        self._data["evolution_log"].append({
            "time": datetime.now().isoformat(),
            "event": event,
            "detail": detail,
        })
        # 保留最近 100 条
        if len(self._data["evolution_log"]) > 100:
            self._data["evolution_log"] = self._data["evolution_log"][-100:]

    def _add_milestone(self, ms_id: str, event: str, detail: str):
        self._data["milestones"].append({
            "id": ms_id,
            "time": datetime.now().isoformat(),
            "event": event,
            "detail": detail,
        })
        self._add_event(event, detail)
        logger.info(f"人格进化里程碑: {event} - {detail}")

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            # 整体替换：对方可能精简过 evolution_log，update 会留下已裁掉的行
            if isinstance(loaded, dict):
                base = {"stage_history": [], "evolution_log": [],
                        "interaction_stats": {"total_exchanges": 0, "snark_count": 0,
                                              "care_count": 0, "share_count": 0,
                                              "comfort_count": 0, "long_replies": 0,
                                              "short_replies": 0},
                        "milestones": [], "created_at": ""}
                base.update(loaded)
                self._data = base
        except Exception:
            pass

    def _save(self):
        try:
            save_json_atomic(self._path, self._data)
            self._note_signature()
        except Exception:
            pass
