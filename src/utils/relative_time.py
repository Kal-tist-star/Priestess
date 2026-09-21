# -*- coding: utf-8 -*-
"""相对时间中文描述 —— 全仓唯一一把尺（批次 7 提取自 episodic_memory._relative_time）

语义与 episodic 原实现**逐字一致**（今天/昨天/N天前/N周前/之前），保证委托重构
零行为变化；检索注入（prompt_builder）与情景记忆（episodic）共用本尺。
now 参数仅供测试注入；解析失败回落 "之前"（与原实现一致）。
"""
from datetime import datetime


def relative_time_cn(timestamp_str: str, now: datetime = None) -> str:
    """ISO 时间串 → 中文相对时间（今天/昨天/N天前/N周前/之前）"""
    try:
        ts = datetime.fromisoformat(timestamp_str)
        now = now or datetime.now()
        delta = now - ts
        if delta.days == 0:
            return "今天"
        elif delta.days == 1:
            return "昨天"
        elif delta.days < 7:
            return f"{delta.days}天前"
        elif delta.days < 30:
            return f"{delta.days // 7}周前"
        else:
            return "之前"
    except Exception:
        return "之前"
