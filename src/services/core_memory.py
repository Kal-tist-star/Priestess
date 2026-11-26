# -*- coding: utf-8 -*-
"""自编辑 core memory（批次 5, MemGPT 式）—— 她自己维护「她对你的认知」

设计:
· 两个文本块: human(她对他的认知) / self(她对这段关系的认知) —— 行列表结构,
  与规则式 user_profile 并存不替代(那边管结构化计数, 这边管自由文本认知);
· LLM 受控工具(MemGPT 原版两操作):
    append  — 追加一行新认知
    replace — 以旧行指纹定位替换; text 为空 = 删行
· 安全约束: 每行 ≤ _MAX_LINE_LEN 字、每块 ≤ _MAX_LINES 行(满则拒收新行)、
  replace 的 old 必须指纹命中现有行(防幻觉改错行)、重复认知指纹拒收;
· 审计: 每次成功编辑会话追加写 logs/core_memory_audit.md(时间/角色/前后值);
· 触发: 每 _INTERVAL 轮后台跑一次(认知沉淀不需每轮), 仅 API 提供商
  (本地队列串行边界同 fact_extractor), 失败静默;
· 开关: PURESIS_CORE_EDIT(默认 1), 判定在调用方(chat_manager)。

## 落盘契约（2026-10-21 B 路线第二批）

认知块是**人设级**状态, 不是会话级: 她在 QQ 上对他多了点了解, 桌面端应该知道。
两个 ChatManager 实例各持一个 CoreMemoryBlocks, 所以:

1. **读前先同步**: `_refresh()` 比 `st_mtime_ns`, 文件比内存新就重读;
2. **写前先同步**: `apply_and_save()` 是"读旧 + 应用 ops + 整份覆盖", 不先重读
   就会把另一实例刚写进去的认知行整份盖掉 —— 这不只是"看不到", 是**真的丢了**。
"""
import copy
import json

from .fact_extractor import fingerprint

BLOCKS = ("human", "self")
_MAX_LINE_LEN = 80
_MAX_LINES = 16
_MAX_OPS = 3
_INTERVAL = 5

_BLOCK_TITLES = {
    "human": "## 你对他的认知（你自己维护）",
    "self": "## 你对这段关系的认知（你自己维护）",
}


def build_prompt(blocks: dict, user_msg: str, ai_msg: str) -> str:
    """构造认知维护提示词: 当前块 + 本轮对话 → ops JSON 数组"""
    lines = [
        "你是记忆管理助手。下面是当前维护的认知块，每行是一条认知。",
        "根据本轮对话，决定是否需要更新。只输出一个 JSON 数组，不要输出其他内容。",
        "操作格式（最多 3 个）：",
        '追加新认知: {"op": "append", "block": "human", "text": "一句话认知"}',
        '修正旧认知: {"op": "replace", "block": "human", "old": "要改的那行原文", "text": "新的行"}',
        '删除过时认知: {"op": "replace", "block": "human", "old": "要删的那行原文", "text": ""}',
        "规则：",
        '- block 只能是 "human"（对他的认知）或 "self"（对你们关系的认知）',
        "- replace 的 old 必须逐字复制现有行",
        "- 只更新可持续的认知，不更新当下情绪和闲聊",
        "- 每条一行、不超过 40 字",
        "- 没有需要更新的就输出 []\n",
        "[当前认知块]",
    ]
    has_any = False
    for block in BLOCKS:
        rows = (blocks or {}).get(block) or []
        if rows:
            has_any = True
            lines.append(f"{block}:")
            lines.extend(f"- {r}" for r in rows)
    if not has_any:
        lines.append("（空 —— 还没有任何认知）")
    lines.append("\n[本轮对话]")
    lines.append(f"用户: {(user_msg or '')[:300]}")
    lines.append(f"你: {(ai_msg or '')[:300]}")
    return "\n".join(lines)


def parse_ops(text: str) -> list:
    """鲁棒解析 ops: 剥围栏 → 取首个 [ 到末个 ] → json.loads → 逐条结构校验。

    合法 op: {"op": "append"|"replace", "block": "human"|"self", "text": str,
              replace 另需 "old": str 非空}。超限/非法条目丢弃, 最多 _MAX_OPS 条。
    """
    if not text:
        return []
    import re
    cleaned = re.sub(r"```[a-zA-Z]*", "", text)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        arr = json.loads(cleaned[start:end + 1])
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out = []
    for item in arr:
        if not isinstance(item, dict):
            continue
        op = item.get("op")
        block = item.get("block")
        text_val = item.get("text")
        if op not in ("append", "replace"):
            continue
        if block not in BLOCKS:
            continue
        if not isinstance(text_val, str):
            continue
        entry = {"op": op, "block": block, "text": text_val.strip()}
        if op == "append":
            if not entry["text"]:
                continue
            if len(entry["text"]) > _MAX_LINE_LEN:
                continue
        else:  # replace
            old = item.get("old")
            if not isinstance(old, str) or not old.strip():
                continue
            entry["old"] = old.strip()
            if entry["text"] and len(entry["text"]) > _MAX_LINE_LEN:
                continue
        out.append(entry)
        if len(out) >= _MAX_OPS:
            break
    return out


def apply_ops(blocks: dict, ops: list) -> tuple:
    """纯函数执行 ops → (new_blocks, applied, audit_lines)。

    append: 空行/超长(parse 已滤)/重复指纹/块满 → 拒;
    replace: old 指纹未命中 → 拒; text 空 = 删行; 新行与块内其他行重复指纹 → 拒。
    blocks 不做就地修改(返回新 dict); audit_lines 每条一句话可读记录。
    """
    new_blocks = {b: list((blocks or {}).get(b) or []) for b in BLOCKS}
    applied, audit = [], []
    for entry in ops or []:
        op, block = entry["op"], entry["block"]
        lines = new_blocks[block]
        fps = [fingerprint(r) for r in lines]
        if op == "append":
            text = entry["text"]
            fp = fingerprint(text)
            if not fp or fp in fps:
                audit.append(f"append {block}: SKIP 重复或空 → {text[:40]}")
                continue
            if len(lines) >= _MAX_LINES:
                audit.append(f"append {block}: SKIP 块满({len(lines)}/{_MAX_LINES}) → {text[:40]}")
                continue
            lines.append(text)
            applied.append(entry)
            audit.append(f"append {block}: + {text}")
        else:  # replace
            old, text = entry["old"], entry["text"]
            fp_old = fingerprint(old)
            idx = next((i for i, f in enumerate(fps) if f == fp_old), -1)
            if idx < 0:
                audit.append(f"replace {block}: SKIP old 未命中 → {old[:40]}")
                continue
            if not text:
                removed = lines.pop(idx)
                applied.append(entry)
                audit.append(f"replace {block}: 删行 - {removed}")
                continue
            fp_new = fingerprint(text)
            others = [f for i, f in enumerate(fps) if i != idx]
            if fp_new in others:
                audit.append(f"replace {block}: SKIP 新行重复 → {text[:40]}")
                continue
            old_line = lines[idx]
            lines[idx] = text
            applied.append(entry)
            audit.append(f"replace {block}: {old_line} → {text}")
    return new_blocks, applied, audit


def get_blocks_text(blocks: dict) -> str:
    """注入格式: 两个块的段落文本; 全空 → ""(不占 prompt 预算)"""
    out = []
    for block in BLOCKS:
        rows = (blocks or {}).get(block) or []
        if rows:
            out.append(_BLOCK_TITLES[block])
            out.extend(f"- {r}" for r in rows)
    return "\n".join(out)


from ..utils.state_lock import locked_state


class CoreMemoryBlocks:
    """per-persona 认知块管理器: 装载/保存/注入文本"""

    def __init__(self, persona: str, path=None):
        from ..utils.path_utils import data_root
        self._persona = persona
        self._path = path or (data_root() / "memories" / f"{persona}_core_blocks.json")
        self._blocks = {b: [] for b in BLOCKS}
        self._file_sig: int = None
        self._load()

    @property
    def blocks(self) -> dict:
        self._refresh()
        return self._blocks

    @property
    def path(self):
        return self._path

    def _refresh(self, force=False) -> None:
        """采纳磁盘上别的实例写过的认知块（人设级状态，多实例共用）。

        没有这一步：桌面端在她自己编辑认知之后读到的还是开局那份，而
        `apply_and_save()` 会把对方新写的行整份盖掉 —— 认知是真的丢。
        """
        if force:
            self._load()
            return
        try:
            sig = self._path.stat().st_mtime_ns
        except OSError:
            return
        if sig != self._file_sig:
            self._load()

    def get_blocks_text(self) -> str:
        self._refresh()
        return get_blocks_text(self._blocks)

    @locked_state
    def apply_and_save(self, ops: list) -> tuple:
        """执行 ops 并落盘(原子覆盖写) → (applied, audit_lines)"""
        # 先采纳别人的写入再执行 ops，否则整份覆盖会把对方刚写的那行盖掉
        self._refresh(force=True)
        new_blocks, applied, audit = apply_ops(self._blocks, ops)
        if applied:
            if not self.save(new_blocks):
                raise OSError("认知块保存失败")
            self._blocks = new_blocks
        return applied, audit

    @locked_state
    def delete_line(self, block: str, index: int) -> str:
        self._refresh(force=True)
        rows = list(self._blocks.get(block) or [])
        if not 0 <= index < len(rows):
            raise IndexError("索引越界")
        removed = rows.pop(index)
        blocks = {name: list(lines) for name, lines in self._blocks.items()}
        blocks[block] = rows
        if not self.save(blocks):
            raise OSError("认知块保存失败")
        self._blocks = blocks
        return removed

    @locked_state
    def clear(self) -> None:
        blocks = {name: [] for name in BLOCKS}
        if not self.save(blocks):
            raise OSError("认知块保存失败")
        self._blocks = blocks

    @locked_state
    def save(self, blocks: dict) -> bool:
        """原子覆盖写: tmp → os.replace。异常返回 False(调用方决定是否吞)。"""
        try:
            data = {
                "persona": self._persona,
                "blocks": {b: list(blocks.get(b) or []) for b in BLOCKS},
            }
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._path, data)
            try:
                self._file_sig = self._path.stat().st_mtime_ns
            except OSError:
                self._file_sig = None
            return True
        except Exception:
            return False

    @locked_state
    def _load(self):
        try:
            if not self._path.exists():
                self._file_sig = None
                return
            sig = self._path.stat().st_mtime_ns
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            blocks = data.get("blocks") if isinstance(data, dict) else None
            if isinstance(blocks, dict):
                for b in BLOCKS:
                    rows = blocks.get(b)
                    self._blocks[b] = [r for r in rows if isinstance(r, str)] if isinstance(rows, list) else []
            self._file_sig = sig
        except Exception:
            self._file_sig = None


def write_audit(persona: str, audit_lines: list, path=None) -> bool:
    """追加写审计日志: 每次 LLM 编辑会话一段(含跳过项, 全量留痕)"""
    if not audit_lines:
        return False
    try:
        from ..utils.path_utils import log_dir
        from datetime import datetime
        target = path or (log_dir() / "core_memory_audit.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with open(target, "a", encoding="utf-8") as f:
            f.write(f"## {stamp} | {persona} | {len(audit_lines)} 条\n")
            for line in audit_lines:
                f.write(f"- {line}\n")
        return True
    except Exception:
        return False


async def maybe_apply_edits(api_client, persona_manager, persona_name: str,
                            user_msg: str, ai_msg: str,
                            exchange_count=None,
                            blocks_path=None, audit_path=None) -> list:
    """每 _INTERVAL 轮一次的后台认知维护编排。任何失败静默返回 []。

    复用 fact_extractor 的接线模式: copy persona 换抽取系统提示 + 低温。
    blocks_path/audit_path: 测试注入用, 生产保持 None 走默认位置。
    """
    if exchange_count is None or exchange_count <= 0 or exchange_count % _INTERVAL != 0:
        return []
    try:
        cm = CoreMemoryBlocks(persona_name, path=blocks_path)
        analyst = copy.copy(persona_manager.get_persona(persona_name))
        analyst.system_prompt = "你是记忆编辑助手。只输出 JSON 数组，不输出任何其他内容。"
        analyst.temperature = 0.1
        response = await api_client.chat(
            messages=[{
                "role": "user",
                "content": build_prompt(cm.blocks, user_msg, ai_msg),
            }],
            persona=analyst,
            scene="extract",
        )
        ops = parse_ops(response or "")
        if not ops:
            return []
        applied, audit = cm.apply_and_save(ops)
        if not applied:
            return []
        write_audit(persona_name, audit, path=audit_path)
        return applied
    except Exception:
        return []
