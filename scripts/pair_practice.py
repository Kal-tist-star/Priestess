"""用配置好的 DeepSeek 和内置人格做隔离对练。每个场景独立，保存可恢复的逐轮记录。"""
import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FISH, WOLF = "大肥鱼", "银狼"

# 场景启动句和中途追加的一句均为编写的台词。其余五句由模型交替生成。
SCENES = {
    "dev_snack": ("你说这包虾片属于海鲜区还是空气区？", "我拿尺量过，袋子真的有一半是空的。"),
    "dev_ticket": ("今天的票我刷了三回，你猜怎么着。", "说真的，最后还是没抢到。我就想抱怨两句，别教我抢。"),
    "joke_stamp": ("给你盖个今日摸鱼冠军章。", "章上写的是全勤，摸鱼冠军是我刚贴上去的。"),
    "joke_price": ("一块饼标原价九十九，现价九块九，这饼经历过什么。", "收银的说原价里包含我震惊的表情。"),
    "serious_save": ("哈哈，我这局存档又把我耍了。", "先别开玩笑了。昨晚搭的桥全没了，我就想骂两句，别教我恢复。"),
    "serious_show": ("排练翻车榜我今天能排第一。", "其实我等了半年才轮到这次上台，现在有点难受，你听我说完就行。"),
    "group_shift": ("我们这个群把等位叫孵蛋。", "门口排了七个，按咱群的说法，我现在在干嘛？"),
    "group_other": ("我们桌游群的孵蛋，意思是攒线索，没人排队。", "我偷偷攒了三张线索，所以我在干嘛？"),
    "strange_rule": ("今天有个人说我在磨月亮，你听过这说法吗？", "我们寝室自己说的，就是半夜洗杯子洗个没完。"),
    "strange_use": ("你知道什么叫冻勺子吗，我指我们自己起的词。", "就是盯着菜单不点单。咱俩都盯十分钟了。"),
    "source_title": ("我就看到了标题《会打拍子的电饭锅》，视频还没点开。", "光凭这个标题，你能看出作者用了哪首歌吗？"),
    "source_line": ("有段视频只传出来一句台词：这班车只收纽扣。", "咱俩手上就这一句。你最想接它哪半句？"),
    "correct_time": ("我约的展好像周六开。", "看岔了，是周日。咱说好哪天去来着？"),
    "correct_item": ("我想给小摊取名叫纸船邮局。", "改了，叫纸船修理铺。帮我写个只带新店名的门牌。"),
}


def store(path, record):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


async def run(args):
    from openai import AsyncOpenAI
    from config.default_personas import DEFAULT_PERSONAS
    from src.core.prompt_builder import PromptBuilder
    from src.models.config import ConfigManager
    from src.services import realtime_info, sticker_service
    from src.utils.text_cleaner import extract_pet_emotion

    cfg = ConfigManager()
    model = cfg.config.deepseek_model
    url = cfg.config.deepseek_base_url or "https://api.deepseek.com"
    if urlparse(url).hostname != "api.deepseek.com" or urlparse(url).scheme != "https":
        raise ValueError("本次对练仅向 DeepSeek 官方 HTTPS 端点发送")
    personas = {p["name"]: p for p in DEFAULT_PERSONAS if p["name"] in (FISH, WOLF)}
    stamp = hashlib.sha256()
    for path in (Path(__file__), ROOT / "config/default_personas.py",
                 ROOT / "config/persona_language_skills.py", ROOT / "src/core/prompt_builder.py",
                 ROOT / "src/services/conversation_knowledge.py"):
        stamp.update(path.read_bytes())
    revision = stamp.hexdigest()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    selected = [k for k in SCENES if args.split == "all" or
                (args.split == "dev") == k.startswith("dev_")]
    gate = asyncio.Semaphore(3)
    async with AsyncOpenAI(api_key=cfg.get_api_key("deepseek"), base_url=url,
                           max_retries=2, timeout=60) as client:
        async def play(key):
            opening, update = SCENES[key]
            log = output / (key + ".json")
            record = json.loads(log.read_text(encoding="utf-8")) if log.exists() else {
                "scene": key, "model": model, "split": "dev" if key.startswith("dev_") else "holdout",
                "revision": revision,
                "turns": [{"speaker": WOLF, "kind": "seed", "text": opening}]}
            if (record.get("revision"), record["model"]) != (revision, model):
                raise ValueError("请用新目录保存不同版本的对练")
            turns = record["turns"]
            for i in range(sum(t["kind"] == "generated" for t in turns), 5):
                if i == 2 and turns[-1]["kind"] != "cue":
                    turns.append({"speaker": WOLF, "kind": "cue", "text": update})
                speaker, other = (FISH, WOLF) if i % 2 == 0 else (WOLF, FISH)
                p = personas[speaker]
                prompt = PromptBuilder.build(base_prompt=p["system_prompt"], persona_name=speaker,
                                             user_query=turns[-1]["text"])
                prompt += f"\n当前与你对话的是朋友{other}。你只发自己的下一条消息。"
                messages = [{"role": "system", "content": prompt}]
                for t in turns:
                    role = "assistant" if t["speaker"] == speaker else "user"
                    if role == messages[-1]["role"]:
                        messages[-1]["content"] += "\n" + t["text"]
                    else:
                        messages.append({"role": role, "content": t["text"]})
                async with gate:
                    response = await client.chat.completions.create(
                        model=model, messages=messages, max_tokens=250, temperature=p["temperature"],
                        presence_penalty=p["presence_penalty"], frequency_penalty=p["frequency_penalty"],
                        top_p=p["top_p"], extra_body={"thinking": {"type": "disabled"}})
                choice = response.choices[0]
                answer = (choice.message.content or "").strip()
                if not answer or choice.finish_reason != "stop":
                    raise RuntimeError(f"{key} 第{i+1}轮未获得完整回复")
                visible = sticker_service.strip_sticker_tags(extract_pet_emotion(answer)[0])
                turns.append({"speaker": speaker, "kind": "generated", "text": visible or "（发了一张表情）",
                              "raw": answer,
                              "returned_model": response.model,
                              "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()})
                store(log, record)
            print(key, "完成", flush=True)

        with patch.object(realtime_info, "get_realtime_service", return_value=SimpleNamespace(get_prompt_text=lambda: "")), \
             patch.object(sticker_service, "offer_sticker_for_prompt", return_value={"offer": False}):
            await asyncio.gather(*(play(k) for k in selected))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--split", choices=("dev", "holdout", "all"), default="all")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="puresis-pair-", ignore_cleanup_errors=True) as scratch:
        os.environ["PURESIS_DATA_ROOT"] = scratch
        try:
            asyncio.run(run(args))
        finally:
            logging.shutdown()
