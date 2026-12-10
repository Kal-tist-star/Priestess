"""QQ native face segments, using the bundled MIT-licensed AstrBot name map."""
import json
import logging
import re
from functools import lru_cache

from ..utils.path_utils import bundle_root


@lru_cache(maxsize=1)
def face_maps():
    try:
        names = json.loads((bundle_root() / "assets/qq/face_map.json").read_text("utf-8"))
        if not isinstance(names, dict):
            raise ValueError("表情映射需要是字典")
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("QQ 表情资源不可用，回退为文本：%s", exc)
        return {}, {}
    labels = {}
    for name, number in names.items():
        labels.setdefault(str(number), name)
    return names, labels


def face_segments(text):
    names, _ = face_maps()
    segments = []
    start = 0
    for match in re.finditer(r"```[\s\S]*?(?:```|$)|`[^`\n]*`|\[([^\[\]\n]{1,12})\]", text):
        face = names.get(match.group(1))
        if face is None:
            continue
        if match.start() > start:
            segments.append({"type": "text", "data": {"text": text[start:match.start()]}})
        segments.append({"type": "face", "data": {"id": str(face)}})
        start = match.end()
    if start < len(text):
        segments.append({"type": "text", "data": {"text": text[start:]}})
    return segments
