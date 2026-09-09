"""实时信息服务 — 天气/新闻/节日/网络热梗

每天自动更新一次，缓存到 data/cache/realtime_info.json。
注入到 AI 的 system prompt 中，让 AI 有实时话题可聊。
"""

import json
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional, List
from ..utils.path_utils import project_root
from ..utils.logger import get_logger

logger = get_logger(__name__)

CACHE_PATH = project_root() / "data" / "cache" / "realtime_info.json"
CACHE_TTL_HOURS = 12  # 缓存有效期

# wttr.in 的 lang=zh 翻译已失效，改用 WWO 天气代码映射中文
_WEATHER_CODE_ZH = {
    113: "晴", 116: "晴间多云", 119: "多云", 122: "阴",
    143: "薄雾", 176: "附近有雨", 179: "附近有雪", 182: "附近有雨夹雪",
    185: "附近有冻雨", 200: "附近有雷阵雨", 227: "风雪", 230: "暴风雪",
    248: "雾", 260: "冻雾", 263: "零星小雨", 266: "小雨", 281: "冻毛毛雨",
    284: "重度冻毛毛雨", 293: "零星小雨", 296: "小雨", 299: "中雨",
    302: "中雨", 305: "大雨", 308: "大雨", 311: "小雨冻雨", 314: "中到重度冻雨",
    317: "小雨夹雪", 320: "中到重度雨夹雪", 323: "零星小雪", 326: "小雪",
    329: "零星中雪", 332: "中雪", 335: "零星大雪", 338: "大雪", 350: "冰粒",
    353: "零星阵雨", 356: "中到重度阵雨", 359: "暴雨", 362: "零星雨夹雪阵雨",
    365: "中到重度雨夹雪阵雨", 368: "零星阵雪", 371: "中到重度阵雪",
    374: "零星冰粒阵雨", 377: "中到重度冰粒阵雨", 386: "零星雷阵雨",
    389: "中到重度雷阵雨", 392: "零星雷阵雪", 395: "中到重度雷阵雪",
}


class RealtimeInfoService:
    """实时信息服务"""

    def __init__(self):
        self._cache: Dict = {}
        self._load_cache()

    def _load_cache(self):
        if CACHE_PATH.exists():
            try:
                with open(CACHE_PATH, "r", encoding="utf-8") as f:
                    self._cache = json.load(f)
            except Exception:
                self._cache = {}

    def _save_cache(self):
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(self._cache, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _is_stale(self, key: str) -> bool:
        """检查缓存是否过期"""
        ts = self._cache.get(f"{key}_updated")
        if not ts:
            return True
        try:
            updated = datetime.fromisoformat(ts)
            return (datetime.now() - updated).total_seconds() > CACHE_TTL_HOURS * 3600
        except Exception:
            return True

    async def update_all(self):
        """更新所有实时信息（异步，并发执行）"""
        self._update_holidays()  # 同步方法，直接调用，无需 await
        tasks = [
            self._update_weather(),
            self._update_memes(),
        ]
        await asyncio.gather(*tasks, return_exceptions=True)
        self._save_cache()
        logger.info("实时信息已更新")

    # ── 天气 ──

    async def _update_weather(self):
        """获取天气信息"""
        if not self._is_stale("weather"):
            return
        try:
            import aiohttp
            # 使用 wttr.in 免费天气 API
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://wttr.in/?format=j1&lang=zh",
                    timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 200:
                        # wttr.in 返回合法 JSON 但 content-type 标成 text/plain，跳过校验直接解析
                        data = await resp.json(content_type=None)
                        current = data.get("current_condition", [{}])[0]
                        area = data.get("nearest_area", [{}])[0]
                        city = area.get("areaName", [{}])[0].get("value", "")
                        temp = current.get("temp_C", "")
                        humidity = current.get("humidity", "")
                        weather_code = int(current.get("weatherCode", 0) or 0)
                        desc_text = _WEATHER_CODE_ZH.get(weather_code, "")
                        if not desc_text:
                            desc = current.get("lang_zh", [{}])
                            desc_text = desc[0].get("value", current.get("weatherDesc", [{}])[0].get("value", "")) if desc else ""

                        self._cache["weather"] = {
                            "city": city,
                            "temp": temp,
                            "humidity": humidity,
                            "desc": desc_text,
                        }
                        self._cache["weather_updated"] = datetime.now().isoformat()
                        logger.info(f"天气已更新: {city} {temp}°C {desc_text}")
        except Exception as e:
            logger.warning(f"天气获取失败: {e}")

    # ── 网络热梗 ──

    async def _update_memes(self):
        """获取网络热梗 — 使用公开 API，无需 key"""
        if not self._is_stale("memes"):
            return
        try:
            import aiohttp
            memes = []
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            }

            # 微博热搜（公开接口）
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        "https://weibo.com/ajax/side/hotSearch",
                        timeout=aiohttp.ClientTimeout(total=15),
                        headers=headers,
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            for item in (data.get("data", {}).get("realtime", []) or [])[:10]:
                                word = item.get("word", "")
                                if word and len(word) <= 20:
                                    memes.append({"source": "微博", "text": word})
            except Exception as e:
                logger.debug(f"微博热搜获取失败: {e}")

            # B站热门搜索（公开接口）
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        "https://api.bilibili.com/x/web-interface/wbi/search/square?limit=10",
                        timeout=aiohttp.ClientTimeout(total=15),
                        headers=headers,
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            trending = data.get("data", {}).get("trending", {})
                            for item in (trending.get("list", []) or [])[:8]:
                                kw = item.get("keyword", "")
                                if kw and kw not in [m["text"] for m in memes]:
                                    memes.append({"source": "B站", "text": kw})
            except Exception as e:
                logger.debug(f"B站热门获取失败: {e}")

            # 百度热搜（公开接口，兜底）
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        "https://top.baidu.com/board?tab=realtime",
                        timeout=aiohttp.ClientTimeout(total=15),
                        headers=headers,
                    ) as resp:
                        if resp.status == 200:
                            text = await resp.text()
                            import re as _re
                            # 从 HTML 中提取热搜词
                            for m in _re.finditer(r'class="c-single-text-ellipsis">(.*?)<', text):
                                word = m.group(1).strip()
                                if word and len(word) <= 20 and word not in [m2["text"] for m2 in memes]:
                                    memes.append({"source": "百度", "text": word})
                                if len(memes) >= 15:
                                    break
            except Exception:
                pass

            if memes:
                self._cache["memes"] = memes[:15]
                self._cache["memes_updated"] = datetime.now().isoformat()
                logger.info(f"热梗已更新: {len(memes[:15])} 条")
            else:
                logger.warning("热梗获取失败: 所有源均不可用")
        except Exception as e:
            logger.warning(f"热梗获取失败: {e}")

    # ── 节日 ──

    def _update_holidays(self):
        """更新节日信息（不需要网络）"""
        now = datetime.now()
        holidays = self._get_upcoming_holidays(now)
        if holidays:
            self._cache["holidays"] = holidays
            self._cache["holidays_updated"] = datetime.now().isoformat()

    def _get_upcoming_holidays(self, now: datetime) -> List[Dict]:
        """获取即将到来的节日"""
        year = now.year
        holidays = []

        # 固定日期的节日
        fixed = [
            (1, 1, "元旦"),
            (2, 14, "情人节"),
            (3, 8, "妇女节"),
            (4, 1, "愚人节"),
            (5, 1, "劳动节"),
            (5, 4, "青年节"),
            (6, 1, "儿童节"),
            (7, 1, "建党节"),
            (8, 1, "建军节"),
            (9, 10, "教师节"),
            (10, 1, "国庆节"),
            (12, 25, "圣诞节"),
            (12, 31, "跨年夜"),
        ]

        for month, day, name in fixed:
            try:
                date = datetime(year, month, day)
                delta = (date - now).days
                if 0 <= delta <= 7:
                    holidays.append({"name": name, "date": date.strftime("%m月%d日"), "days_left": delta})
            except Exception:
                pass

        # 农历节日（简化版，只列几个重要的）
        lunar_approx = [
            (1, "春节"), (1, "元宵节"),
            (4, "清明节"), (5, "端午节"),
            (7, "七夕"), (7, "中元节"),
            (8, "中秋节"), (9, "重阳节"),
            (12, "除夕"),
        ]

        return holidays

    # ── 获取注入文本 ──

    def get_prompt_text(self) -> str:
        """获取注入 prompt 的文本"""
        parts = []

        # 天气
        weather = self._cache.get("weather")
        if weather:
            parts.append(f"当前天气: {weather.get('city', '')} {weather.get('temp', '')}°C {weather.get('desc', '')}")

        # 节日
        holidays = self._cache.get("holidays", [])
        if holidays:
            for h in holidays:
                parts.append(f"即将到来: {h['name']}（{h['days_left']}天后）")

        # 热梗
        memes = self._cache.get("memes", [])
        if memes:
            meme_texts = [f"{m['text']}" for m in memes[:8]]
            parts.append(f"今日热梗/热搜: {'、'.join(meme_texts)}")

        if not parts:
            return ""

        return "## 实时信息\n" + "\n".join(f"- {p}" for p in parts)


# 全局单例
_service_instance = None

def get_realtime_service() -> RealtimeInfoService:
    global _service_instance
    if _service_instance is None:
        _service_instance = RealtimeInfoService()
    return _service_instance
