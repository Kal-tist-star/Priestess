# -*- coding: utf-8 -*-
"""角色生活日程表（批次 6, 生活模拟层 B 方案）

按角色人设定制的日常活动池: sleep-time 期间生活模拟器从「当前时段的池」采样,
生成她这段时间在做什么的第一人称片段。
结构先例: config/persona_language_skills.py（prompt_builder 同款引入方式）。

约定:
- slots 按 hours=(起, 止) 半开区间路由, 必须无缝覆盖 0-24;
- 未登记角色走 "default" 兜底池(通用都市日常) —— 新角色零成本接入;
- activities 是**事件描述短语**(第三人称素材口吻), 人称转换交给模拟提示词。
"""

# 通用兜底(未登记角色): 都市日常
_DEFAULT_ACTIVITIES = {
    "slots": [
        ({"hours": (0, 6), "label": "深夜"},
         ["翻来覆去睡不着", "熬夜刷手机", "刚做完手头的事准备睡"]),
        ({"hours": (6, 9), "label": "早晨"},
         ["刚被闹钟吵醒", "在洗漱发呆", "赶着出门"]),
        ({"hours": (9, 12), "label": "上午"},
         ["在忙手头的工作", "摸鱼刷网页", "开会开到走神"]),
        ({"hours": (12, 14), "label": "中午"},
         ["纠结午饭吃什么", "吃完饭犯困", "午休趴了一会儿"]),
        ({"hours": (14, 18), "label": "下午"},
         ["在赶下午的活", "喝着奶茶摸鱼", "被琐事缠身"]),
        ({"hours": (18, 21), "label": "傍晚"},
         ["在回家路上", "刚吃完晚饭", "窝在沙发上放空"]),
        ({"hours": (21, 24), "label": "夜晚"},
         ["窝在被子里追剧", "打游戏打到一半", "睡前刷视频"]),
    ]
}

LIFE_SCHEDULES = {
    "银狼": {
        # 星穹铁道 · 星核猎手的天才黑客少女: 夜猫子 / 终端 / 游戏 / 补觉
        "slots": [
            ({"hours": (0, 6), "label": "深夜"},
             ["还醒着, 摆弄刚搞到手的终端", "入侵模拟练手, 刚破了一层防火墙",
              "赖在床上刷数据流, 越刷越精神", "刚写完一个小工具在调试"]),
            ({"hours": (6, 9), "label": "早晨"},
             ["刚睡下没多久, 被吵醒了", "抱着枕头赖床, 拒绝清醒",
              "顶着一头乱毛在找吃的"]),
            ({"hours": (9, 12), "label": "上午"},
             ["补觉中, 世界别来烦我", "半梦半醒地回着消息",
              "睡醒了, 趴在桌上发呆"]),
            ({"hours": (12, 14), "label": "中午"},
             ["一边吃外卖一边挖新数据源", "刚醒, 胃里空空在翻零食",
              "对着终端发呆, 顺手扫了一遍网络"]),
            ({"hours": (14, 18), "label": "下午"},
             ["在打排位, 连胜中心情不错", "给装备做例行维护",
              "研究新拿到手的加密协议", "窝在椅子上打游戏, 偶尔看看消息"]),
            ({"hours": (18, 21), "label": "傍晚"},
             ["琢磨晚饭吃什么, 大概率又是速食", "在外卖软件上反复横跳",
              "边吃东西边看技术论坛"]),
            ({"hours": (21, 24), "label": "夜晚"},
             ["精神来了, 正在网上闲逛", "开了个新游戏, 刚摸清机制",
              "躺着看漫画, 看得很入神", "盯着窗外出神, 手指无意识敲着桌面"]),
        ],
    },
}


def get_schedule(persona: str) -> dict:
    """取角色日程; 未登记 → default 兜底"""
    return LIFE_SCHEDULES.get(persona) or _DEFAULT_ACTIVITIES


def get_slot(persona: str, hour: int) -> dict:
    """按小时路由时段: {label, activities, hours}; hour 取 0-23"""
    sched = get_schedule(persona)
    for meta, activities in sched["slots"]:
        start, end = meta["hours"]
        # 深夜跨零点: (0,6) 用 [start, end); 22-24 与 0-6 不跨界直接命中
        if start <= hour < end:
            return {"label": meta["label"], "hours": meta["hours"], "activities": list(activities)}
    # 理论不可达(覆盖校验由门禁钉); 防御性回落深夜
    meta, activities = sched["slots"][0]
    return {"label": meta["label"], "hours": meta["hours"], "activities": list(activities)}
