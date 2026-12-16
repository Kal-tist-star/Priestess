"""离线汇总 JSONL 中的 persona/reply。报告和错误信息都不包含回复。"""

import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.persona_drift_detector import PERSONA_SIGNATURES, PersonaDriftDetector
from src.utils.atomic_json import save_json_atomic


def summarize(lines):
    groups = {}
    total = 0
    for index, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            raise ValueError(f"第 {index} 行 JSON 无效") from None
        name = row.get("persona") if isinstance(row, dict) else None
        if not isinstance(name, str) or name not in PERSONA_SIGNATURES:
            raise ValueError(f"第 {index} 行角色无签名")
        reply = row.get("reply")
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError(f"第 {index} 行回复无效")
        report = PersonaDriftDetector.check(reply, name)
        stats = groups.setdefault(name, dict(count=0, mean_score=0.0, flagged=0))
        stats["count"] += 1
        stats["mean_score"] += (report.drift_score - stats["mean_score"]) / stats["count"]
        stats["flagged"] += int(report.should_retry)
        total += 1
    if not total:
        raise ValueError("输入为空")
    return {"total": total, "personas": groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.input.resolve() in (args.out.resolve(), Path(str(args.out) + ".tmp").resolve()):
            parser.error("输出不能覆盖样本")
        with args.input.open(encoding="utf-8-sig") as source:
            result = summarize(source)
        save_json_atomic(args.out, result)
    except (OSError, UnicodeError):
        parser.error("请检查输入编码和文件权限")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
