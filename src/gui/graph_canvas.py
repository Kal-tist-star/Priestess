"""记忆星图画布 —— QWebEngineView 承载的内嵌引擎，批 8 / 定调 1/2/3/11 的正文。

为什么是 QWebEngineView
-----------------------
计划书 §4 路线 D（已批准）：星图是"重表现面"，QSS/QPainter 的几何动画上限
撑不起"整张图是活的"；同时调研明确**不引第三方图谱库**（force-graph UMD 要
打包随身带，而本仓的节点量级是几百，自己写的引擎毫秒级）。所以引擎直接
移植 mockup `d-v3.html`——它就是 §2.1.1 动效三件套的规格出处（演示帧
`d-v3-motion.mp4`）——加上 QWebChannel 数据桥。零 CDN、零 npm，离线可用。

结构（谁负责什么）
------------------
Python 侧：
  `payload_from_graph()`  kg.GraphData → 桥 JSON（纯函数，门禁盖）
  `diff_positions()`      增量时给新节点算"锚邻位"——不重算全图（定调 2）
  `_Bridge(QObject)`      数据桥：积压-补推的时序收口 + node_selected 回程信号
  `GraphCanvas(QWidget)`  组装视图 + 公开 API：
      set_persona(name)   整图切换（定调 3）
      refresh()           从库全量重推
      grow()              增量生长：新节点 fresh + 呼吸环（定调 2）
      set_running(False)  后台全停（定调 11 ③）——Qt 侧兜底，浏览器自己的
                          document.hidden 未必在最小化时触发，主程序再推一次

JS 侧（内嵌 HTML）：每节点 Lissajous 轨道（21–42s / 6–19px）+ 整图呼吸
（GX=7.0·cos(0.105t)、GY=5.2·sin(0.082t)）+ 一阶指数平滑（a=1-exp(-dt/190)，
**不许二阶弹簧**——欠阻尼过冲肉眼就是抖）+ JS 驱动呼吸环（r+3+ph·9 /
0.85(1-ph)，2.6s）+ 记忆脉冲 5–8.2s 一条链。数值即规格，见定调 11。

导入序（⚠️ 全仓只有这一处碰 WebEngine 的全局约束）
--------------------------------------------------
`QtWebEngineWidgets` 必须在 **QApplication 存在之前** import。本模块在顶部
import 它，而本模块只被 main_window 在模块层 import —— main.py 是先
import MainWindow 再建 QApplication 的（main.py:202 → :206），次序成立。
机器上没装 PyQt6-WebEngine 时降级为不可用（`WEBENGINE_AVAILABLE=False`），
星图区显示一行说明，主程序其余部分照常 —— 素材缺失按可选增强对待是本仓
既定口径。
"""

from __future__ import annotations

import heapq
import json
import math
import os
import zlib

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..services import knowledge_graph as kg

__all__ = ["GraphCanvas", "payload_from_graph", "diff_positions",
           "WEBENGINE_AVAILABLE"]

# Chromium 的启动旗标必须在**第一个 QWebEngineView 构造之前**定好（首次构造
# 即拉起子进程，之后改环境变量无效）。--disable-gpu 在远程桌面/无显存机器上
# 保命；星图是纯 SVG，不吃 GPU 加速的便宜。
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

try:            # 导入序见模块 docstring；缺包只砍星图，不砍整个程序
    from PyQt6.QtWebEngineWidgets import QWebEngineView      # noqa: F401
    WEBENGINE_AVAILABLE = True
except ImportError as _we_err:   # 静默降级曾让"为什么星图是占位符"无账可查
    QWebEngineView = None
    WEBENGINE_AVAILABLE = False
    import logging as _logging
    _logging.getLogger(__name__).warning(
        "QtWebEngine 不可用, 星图降级为占位件 —— 原因: %s", _we_err)


# ── 纯函数（门禁直接盖这里） ────────────────────────────────────────────

MAX_CANVAS_NODES = 48   # 画布密度上限（mockup 口径）。真库 746 条消息能长出
                        # 127 个节点，全画 = 一团黑点；按权重截顶，核心必留。

def pick_nodes(data: kg.GraphData, max_nodes: int = MAX_CANVAS_NODES) -> set[str]:
    """画布上要画哪些节点 —— **按连通性挑，不是按权重砍**。

    纯按 weight 取前 N 个会挑出一堆互相不连的记忆：链 A-B-C 里只选中 A 和 C，
    B 被砍掉，两个端点当场变成孤岛，画面上是一地散点。所以从核心出发做
    优先队列 BFS（优先扩高权重节点），选出来的必然是一块连通的子图。
    """
    by_key = {n.key: n for n in data.nodes}
    cores = [n.key for n in data.nodes if n.kind == kg.KIND_CORE]
    if not cores:                      # 没有核心就退回纯权重截顶
        return {n.key for n in sorted(data.nodes,
                                      key=lambda n: (-n.weight, n.key))[:max_nodes]}

    adj: dict[str, list[str]] = {}
    for e in data.edges:
        adj.setdefault(e.a, []).append(e.b)
        adj.setdefault(e.b, []).append(e.a)

    keep = set(cores)
    heap: list[tuple[float, str]] = []
    for c in cores:
        for k in adj.get(c, ()):
            if k in by_key and k not in keep:
                heapq.heappush(heap, (-by_key[k].weight, k))
    while heap and len(keep) < max_nodes:
        _, k = heapq.heappop(heap)
        if k in keep:
            continue
        keep.add(k)
        for nk in adj.get(k, ()):
            if nk in by_key and nk not in keep:
                heapq.heappush(heap, (-by_key[nk].weight, nk))
    if len(keep) < max_nodes:          # 连通分量比上限小就按权重补齐
        for n in sorted(data.nodes, key=lambda n: (-n.weight, n.key)):
            if n.key not in keep:
                keep.add(n.key)
                if len(keep) >= max_nodes:
                    break
    return keep


def subset_graph(data: kg.GraphData, keys: set[str]) -> kg.GraphData:
    """只留这些节点的子图。

    **布局必须跑在子图上。** 原来是对全量跑布局再筛节点：斥力按 127 个算，
    筛掉 79 个之后空出来的位置不会重新分配，结果是中间挤成一坨、四周一大圈
    空当 —— 这正是"又挤又空"的成因。
    """
    return kg.GraphData(
        nodes=[n for n in data.nodes if n.key in keys],
        edges=[e for e in data.edges if e.a in keys and e.b in keys],
        stats=dict(data.stats or {}),
    )


# 半径分层：core > entity > memory。这是画布上唯一读得出"主次"的信号 ——
# 三类挤在同一个区间（原来的 9–19）时，眼睛分不清哪颗是记忆哪颗是实体。
_RADIUS_CORE = 24.0
_RADIUS_ENTITY_BASE = 10.0
_RADIUS_ENTITY_SPAN = 2.5
_RADIUS_MEMORY_BASE = 4.0
_RADIUS_MEMORY_SPAN = 2.0


def radius_for(kind: str, weight: float) -> float:
    w = max(0.0, min(1.0, float(weight)))
    if kind == kg.KIND_CORE:
        return _RADIUS_CORE
    if kind == kg.KIND_ENTITY:
        return round(_RADIUS_ENTITY_BASE + _RADIUS_ENTITY_SPAN * w, 1)
    return round(_RADIUS_MEMORY_BASE + _RADIUS_MEMORY_SPAN * w, 1)


def payload_from_graph(data: kg.GraphData, positions: dict, *, accent: str,
                       bg: str, persona: str,
                       fresh_keys=(), max_nodes: int = MAX_CANVAS_NODES) -> dict:
    """kg.GraphData → 桥 JSON。纯函数：同样的输入永远同样的输出。

    半径在 Python 侧算定（weight → 像素），JS 只管动不管量 —— "视觉规格
    决策不自动化"，量在数据层定死。

    `showLabel`：记忆节点不画字。真库里 118/127 是记忆，每条标签是用户原话的
    一截，全画出来就是一团墨 —— 记忆本来就该"想起来才看"，点开卡片才是它的
    正文。字只留给能代表"这是什么"的实体和核心。
    """
    fresh = set(fresh_keys or ())
    keep = pick_nodes(data, max_nodes)
    nodes = []
    for n in data.nodes:
        if n.key not in keep:
            continue
        pos = positions.get(n.key)
        if pos is None:
            continue
        nodes.append({
            "key": n.key, "label": n.label, "kind": n.kind,
            "x": round(pos[0], 1), "y": round(pos[1], 1),
            "r": radius_for(n.kind, n.weight),
            "used": bool(n.used), "fresh": n.key in fresh,
            "timesUsed": n.used,
            "showLabel": n.kind != kg.KIND_MEMORY,
            "detail": n.detail or "",
            # `sal` 以前取的是 weight(节点显示权重, 用来定半径), 卡片上却写着
            # "显著度" —— 两个数在真库里能差出 0.4。显著度是业务字段, 单给。
            "sal": round(float(getattr(n, "weight", 0.0) or 0.0), 2),
            "sig": round(float(getattr(n, "significance", 0.0) or 0.0), 2),
            "created": getattr(n, "created", "") or "",
            "last": getattr(n, "last_recalled", "") or "",
            "recall": int(getattr(n, "recall", 0) or 0),
            "cat": getattr(n, "category", "") or "",
            "emo": getattr(n, "emotion", "") or "",
            "sid": getattr(n, "session_id", "") or "",
            "evid": int(getattr(n, "evidence", 0) or 0),
        })
    keys = {n["key"] for n in nodes}
    edges = [{"a": e.a, "b": e.b, "cross": e.kind == kg.EDGE_CROSS}
             for e in data.edges if e.a in keys and e.b in keys]
    return {
        "persona": persona, "accent": accent, "bg": bg,
        "nodes": nodes, "edges": edges,
        "stats": dict(data.stats or {}),
    }


def _stable_angle(key: str) -> float:
    """新节点外推角。⚠️ 不能用内置 hash() —— str 的 hash 进程间随机化
    (PYTHONHASHSEED)，"可复现"就成了一句谎话。crc32 全进程一致。"""
    return (zlib.crc32(key.encode("utf-8")) % 360) * math.pi / 180.0


def diff_positions(old_pos: dict, data: kg.GraphData,
                   full_layout: dict) -> tuple[dict, list]:
    """增量生长：只给**新节点**定位，老节点纹丝不动（增量更新不重算，定调 2）。

    新节点的落点 = 它第一个已存在邻居的当前位置 + 46px 外推（方向由 key 的
    crc32 定，同一节点永远同一个方向；没有活邻居就贴着任意已有节点）。
    返回 (新节点的落点表, 新 key 列表)。
    """
    fresh = [k for k in full_layout if k not in old_pos]
    if not fresh:
        return {}, []
    new_pos: dict[str, tuple[float, float]] = {}
    keys = set(old_pos)
    for k in fresh:
        anchor = None
        for e in data.edges:
            if e.a == k and e.b in keys:
                anchor = e.b
                break
            if e.b == k and e.a in keys:
                anchor = e.a
                break
        if anchor is None:      # 没有活邻居：贴着任意一个已有节点
            anchor = next(iter(old_pos))
        ax, ay = old_pos[anchor]
        ang = _stable_angle(k)
        new_pos[k] = (round(ax + 46.0 * math.cos(ang), 1),
                      round(ay + 46.0 * math.sin(ang), 1))
    return new_pos, fresh


# ── 内嵌页面（HTML + 引擎） ────────────────────────────────────────────

# 字号占位（__FS_*__）：页面里的字全部从**用户的字号设置**算出来
# （styles.chat_font_px），写死像素会被 test_no_literal_px_font_size_in_qt_qss
# 判红 —— 那条门禁的理由在网页里同样成立：设置里那格字号必须到得了每一个字。
_PAGE_TEMPLATE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
  __FONT_FACE__
  :root{
    --bg0:#060a13;--ink:#e9eef8;--ink2:#a9b5cc;--ink3:#68758f;
    --acc:#7f97ff;--acc2:#54d2ff;--panel:rgba(13,20,36,.72);
    --line:rgba(148,180,255,.16);--edgeT:rgba(255,255,255,.09);--edgeB:rgba(0,0,0,.12);
    --edge:rgba(148,180,255,.20);--sh:.42;
    --n-core:#dfe7ff;--n-ent:#93a7e8;--n-mem:#5f76c9;--n-master:#e4c87e}
  /* 纸窗墨阶（payload.mode=light）: 宣纸底 + 水墨星图 + 黛青连线 */
  body.ink{
    --bg0:#f6f2e6;--ink:#33302a;--ink2:#6a6252;--ink3:#8a8168;
    --acc:#4a56a8;--acc2:#b5472f;--panel:rgba(253,251,244,.85);
    --line:rgba(64,60,48,.15);--edgeT:rgba(255,255,255,.7);--edgeB:rgba(66,50,90,.05);
    --edge:rgba(51,48,42,.20);--sh:.12;
    --n-core:#33302a;--n-ent:#5a544a;--n-mem:#98917f;--n-master:#b5472f}
  html,body{margin:0;height:100%;overflow:hidden;
    font-family:"LXGW WenKai Lite","LXGW WenKai","KaiTi","Microsoft YaHei UI","Microsoft YaHei",sans-serif}
  body{color:var(--ink);
    background:
      radial-gradient(900px 420px at 22% -6%, var(--acc-soft, rgba(111,123,255,.14)), transparent 68%),
      radial-gradient(760px 520px at 82% 108%, rgba(84,210,255,.07), transparent 70%),
      radial-gradient(1100px 300px at 50% 62%, rgba(120,140,220,.05), transparent 75%),
      linear-gradient(180deg,var(--bg0), color-mix(in srgb, var(--bg0) 86%, #000000))}
  body.ink{
    background:
      radial-gradient(760px 420px at 18% -8%, rgba(214,236,240,.55), transparent 68%),
      radial-gradient(620px 480px at 80% 106%, rgba(240,220,170,.35), transparent 72%),
      linear-gradient(180deg,#faf5e8,#efe9d8)}
  body.ink .dust{opacity:.35}
  .dust{position:absolute;inset:0;pointer-events:none;
    background-image:radial-gradient(rgba(190,205,255,.5) 1px,transparent 1.4px),
      radial-gradient(rgba(255,255,255,.35) 1px,transparent 1.4px);
    background-size:210px 190px,120px 140px;background-position:0 0,60px 80px;opacity:.5}
  .glowband{position:absolute;inset:0;pointer-events:none;
    background:radial-gradient(46% 30% at 50% 52%, rgba(127,151,255,.10), transparent 70%)}
  svg.map{position:absolute;inset:0;width:100%;height:100%;display:block}
  .edge{stroke:var(--edge);stroke-width:1;fill:none;stroke-linecap:round}
  .edge.x{stroke:var(--acc2);stroke-dasharray:5 4}
  .edge.hot{stroke:var(--acc);stroke-width:1.6}
  .edge.hl{stroke:var(--acc);stroke-width:1.6}
  .edge.dim{opacity:.06}
  .node{cursor:pointer}
  .node circle.body{fill:var(--n-mem);stroke:var(--n-ent);stroke-width:1}
  .node.entity circle.body{fill:var(--n-ent);stroke:#c6d2f8;stroke-width:1.2}
  .node.master circle.body{fill:var(--n-master);stroke:none}
  /* 核心球必须有自己的填充。默认那条给的是 --n-mem，而球上压着一枚
     42px 的白心光晕 —— 两者叠起来整颗球被吞成一个白圆（实机现场）。
     这里改成深底 + accent 描边，光晕只负责球外那圈辉 */
  .node.core circle.body{fill:#141a28 !important;
    stroke:var(--acc);stroke-width:1.6}
  .node.core circle.core-c{filter:drop-shadow(0 0 14px var(--acc))}
  /* 记忆点：比背景亮一档就够，但不许淡到看不见 ——
     半径只有 4–6px，再叠 opacity:.5 就融进底色了（"图看着空"的真因） */
  .node.memory circle.body{fill:color-mix(in srgb, var(--n-mem) 62%, var(--bg0));
    stroke:rgba(148,180,255,.45);stroke-width:1}
  .node.used circle.body{stroke-width:1.6}
  .node text{fill:var(--ink);font-size:__FS_LABEL__px;text-anchor:middle;pointer-events:none;
    paint-order:stroke;stroke:var(--bg0);stroke-width:3px;stroke-linejoin:round}
  .node.dim text{opacity:.3}
  .node.dim{opacity:.86}
  .node.faded{opacity:.07}
  .node:hover circle.body{stroke-width:2.2}
  .node.selected circle.body{stroke:var(--acc);stroke-width:2.2}
  .node.selected text{opacity:1}
  body.page .node.memory:not(.selected) text{display:none}
  .node circle.freshring{fill:none;stroke:var(--acc);stroke-width:1.5}
  .spawn-ring{fill:none;stroke:var(--acc);stroke-opacity:.6;stroke-width:1.5;
    transform-box:fill-box;transform-origin:center;animation:spawnRing 3.2s ease-out forwards}
  @keyframes spawnRing{0%{transform:scale(.35);opacity:.75}70%,100%{transform:scale(2.3);opacity:0}}
  /* ── HUD（深空星仪页） ── */
  .hud{position:absolute;z-index:5}
  .glass{background:var(--panel);border:1px solid var(--line);border-radius:14px;
    backdrop-filter:blur(18px) saturate(1.2);-webkit-backdrop-filter:blur(18px) saturate(1.2);
    box-shadow:inset 0 1px 0 var(--edgeT),inset 0 -1px 0 var(--edgeB),0 8px 24px rgba(0,0,0,var(--sh))}
  .brand{left:16px;top:14px;display:flex;align-items:center;gap:9px;padding:9px 16px}
  .brand .mark{color:var(--acc);font-size:__FS_KIND__px}
  .brand .t{font-weight:600;font-size:__FS_NAME__px;letter-spacing:.26em}
  .brand .sub{font-size:__FS_KIND__px;color:var(--ink3);letter-spacing:.08em}
  .search{left:16px;top:64px;width:250px;display:flex;align-items:center;gap:8px;padding:9px 14px}
  .search input{flex:1;background:transparent;border:none;outline:none;color:var(--ink);
    font-size:__FS_CARD__px}
  .search input::placeholder{color:var(--ink3)}
  .search .k{font-size:__FS_LEGEND__px;color:var(--ink3);border:1px solid var(--line);
    padding:2px 5px;border-radius:4px}
  #stats{right:16px;top:14px;display:flex;gap:16px;padding:10px 18px}
  #stats div{text-align:right}
  #stats em{font-style:normal;display:block;font-size:__FS_LEGEND__px;color:var(--ink3);letter-spacing:.14em}
  #stats b{font-size:__FS_NAME__px;line-height:1.4}
  #stats b.acc{color:var(--acc)}
  /* 信息卡（右侧固定, EVE 式） */
  #card{right:16px;top:86px;width:300px;left:auto;bottom:auto;max-width:none;
    padding:14px 16px;display:none;position:absolute;z-index:5;
    background:var(--panel);border:1px solid var(--line);border-radius:14px;
    backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);
    box-shadow:inset 0 1px 0 var(--edgeT),inset 0 -1px 0 var(--edgeB),0 8px 24px rgba(0,0,0,var(--sh))}
  #card .k{font-size:__FS_KIND__px;color:var(--acc);letter-spacing:.18em}
  #card-close{float:right;cursor:pointer;color:var(--ink2);background:transparent;
    border:1px solid var(--line);border-radius:4px;padding:0 7px;font:inherit}
  #card-close:hover,#card-close:focus-visible{color:var(--ink);border-color:var(--acc)}
  #card .nm{font-size:__FS_NAME__px;font-weight:600;margin-top:4px;line-height:1.4}
  #card .dt{font-size:__FS_CARD__px;line-height:1.7;color:var(--ink2);margin-top:7px;
    display:-webkit-box;-webkit-line-clamp:5;-webkit-box-orient:vertical;overflow:hidden}
  body.page #card .dt{display:block;white-space:pre-wrap;max-height:144px;overflow:auto}
  #card .sal{height:3px;border-radius:2px;background:var(--line);margin-top:10px;overflow:hidden}
  #card .sal i{display:block;height:100%;background:linear-gradient(90deg,var(--acc),var(--acc2));border-radius:2px}
  #card .meta{display:flex;justify-content:space-between;margin-top:6px;
    font-size:__FS_LEGEND__px;color:var(--ink3)}
  /* 详情卡字段表（v6 记忆星图页）：左标签右取值，长串省略号截断 —— 参考图那张
     卡要的是"这条记忆什么时候来的、被想起来几次、从哪段对话里长出来的"。 */
  #card .kv{margin-top:11px;display:flex;flex-direction:column;gap:5px}
  #card .kv > div{display:flex;justify-content:space-between;gap:10px;
    font-size:__FS_LEGEND__px;color:var(--ink3)}
  #card .kv b{color:var(--ink2);font-weight:500;text-align:right;max-width:64%;
    overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  /* 图例（左下） */
  #legend{left:16px;bottom:14px;right:auto;top:auto;display:flex;gap:13px;padding:8px 14px;
    font-size:__FS_LEGEND__px;color:var(--ink3);align-items:center}
  /* ── 氛围底形态(page_mode=False): HUD 紧凑化, 让位 rail 与聊天柱 ── */
  body:not(.page) .search{display:none}
  body.page .search{display:none}
  body.page .brand{display:none}
  body.page{color-scheme:dark}
  body.page.ink{color-scheme:light}
  @media (max-width: 680px){
    body.page #stats{display:none}
    body.page #card{width:min(360px, calc(100% - 64px));top:auto;bottom:12px;
      max-height:42vh;overflow:auto}
    body.page #legend{display:none}
  }
  body:not(.page) .brand{left:84px;top:10px}
  body:not(.page) #stats{display:none}   /* 与 brand 玻璃卡重叠; 节点数在主窗状态条 */
  body:not(.page) #card{left:84px;bottom:44px;right:auto;top:auto;width:300px}
  #legend i{width:7px;height:7px;border-radius:50%;display:inline-block;
    border:1.5px solid var(--n-ent);vertical-align:-1px;margin-right:4px}
  #legend i.c{background:color-mix(in srgb, var(--n-core) 20%, var(--bg0));border-color:var(--acc)}
  #legend i.e{background:var(--n-ent)}
  #legend i.u{background:var(--acc)}
  #legend i.x{border:none;width:14px;height:0;border-top:2px dashed var(--acc2);
    border-radius:0;vertical-align:2px}
</style></head><body class="__BODY_CLASS__">
<div class="dust"></div><div class="glowband"></div>
<svg class="map" id="svg"></svg>

<div class="hud brand glass">
  <span class="mark">◆</span><span class="t" style="font-size:__FS_TITLE__px" id="brand-t">MEMORY</span>
  <span class="sub" id="brand-sub">// 星图</span>
</div>
<div class="hud search glass">
  <span style="color:var(--ink3);font-size:__FS_KIND__px">⌕</span>
  <input type="text" id="searchbox" placeholder="搜索记忆 / 实体…（回车定位并点亮）" aria-label="搜索星图节点">
  <span class="k">Esc 清除</span>
</div>
<div id="stats" class="hud glass"></div>
<aside id="card" aria-live="polite">
  <button id="card-close" type="button" aria-label="关闭记忆详情">×</button>
  <div class="k" id="dc-kind"></div><div class="nm" id="dc-nm"></div>
  <div class="dt" id="dc-dt"></div>
  <div class="sal" id="dc-sal-row" style="display:none"><i id="dc-sal"></i></div>
  <div class="kv">
    <div><span>显著度</span><b id="dc-sig">—</b></div>
    <div><span>创建</span><b id="dc-created">—</b></div>
    <div><span>最后引用</span><b id="dc-last">—</b></div>
    <div><span>引用次数</span><b id="dc-recall">—</b></div>
    <div><span>分类</span><b id="dc-cat">—</b></div>
    <div><span>情绪</span><b id="dc-emo">—</b></div>
    <div><span>来源</span><b id="dc-src">—</b></div>
  </div>
  <div class="meta"><span id="dc-used"></span><span id="dc-salv">显著度 —</span></div>
</aside>
<div id="legend" class="hud glass">
  <span><i class="c"></i>核心</span>
  <span><i class="e"></i>实体</span>
  <span><i></i>记忆</span>
  <span><i style="background:var(--n-master);border-radius:1px;transform:rotate(45deg)"></i>主人设定</span>
  <span><i class="x"></i>跨人设边</span>
</div>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<script>
"use strict";
var NS = "http://www.w3.org/2000/svg";
var svg = document.getElementById("svg");
var NODES = [], EDGES = [];
var LABEL_QUEUE = [];          // paint 每帧重建，交给 placeLabels 做避让
var nodeEl = {}, lineEl = {}, flowEl = {};
var clock = 0, running = true, dragging = null;
var PULSE = {chain: null, t0: 0, next: 1100};
var HL = {}, accent = "#7f97ff";
var bridge = null;
var pageMode = document.body.classList.contains("page"), selectedKey = "";
var VIEW = {cx: null, cy: null, w: 0};   /* viewBox 状态; cx/cy=null = 首次按窗口中心推导
   （N6 实测: 初始 (0,0) 会把 viewBox 拉到负象限, 整张星图"缩"进右下角） */

function hash32(s){ var h = 2166136261;
  for (var i = 0; i < s.length; i++){ h ^= s.charCodeAt(i); h = (h * 16777619) >>> 0; }
  return h; }
function rng(seed){ return function(){
  seed = (seed + 0x6D2B79F5) >>> 0;
  var t = seed; t = Math.imul(t ^ (t >>> 15), 1|seed);
  t ^= t + Math.imul(t ^ (t >>> 7), 61|t); return ((t^t>>>14)>>>0)/4294967296; }; }

function orbits(n){
  n.hx = n.x; n.hy = n.y;
  var r = rng(hash32(n.key));
  var period = 24 + r() * 22;
  n.wx = 6.2832 / period;  n.wy = 6.2832 / (period * (0.8 + r() * 0.4));
  n.ax = 4 + r() * 9;      n.ay = 4 + r() * 9;
  n.px = r() * 6.2832;     n.py = r() * 6.2832;
  n.x = n.hx; n.y = n.hy;
}

function applyFull(d){
  accent = d.accent || accent;
  if (d.mode !== undefined){
    document.body.classList.toggle("ink", d.mode === "light");
  }
  NODES = d.nodes.slice(); EDGES = d.edges.slice();
  selectedKey = "";
  VIEW = {cx: null, cy: null, w: 0};
  NODES.forEach(orbits);
  build();
  var s = d.stats || {};
  document.getElementById("brand-sub").textContent =
    "// " + (d.persona || "") + " · 记忆星图";
  /* 统计三连（照参考页的排法）：光点总数 / 长期记忆 / 人格核心。
     "长期"= significance ≥ 0.6 的记忆 —— 阈值写在这里而不是数据层，因为它只
     决定**这一栏数字怎么读**，不参与布局或半径。 */
  var total = (s.memories != null ? s.memories : NODES.length);
  var longm = NODES.filter(function(n){
    return n.kind === "memory" && (n.sig || 0) >= 0.6; }).length;
  var cores = NODES.filter(function(n){ return n.kind === "core"; }).length;
  document.getElementById("stats").innerHTML =
    '<div><em>记忆</em><b>' + total + '</b></div>' +
    '<div><em>长期记忆</em><b>' + longm + '</b></div>' +
    '<div><em>人格核心</em><b class="acc">' + cores + '</b></div>';
  document.documentElement.style.setProperty("--accent", accent);
  hideCard();
}

function applyDelta(d){
  (d.nodes || []).forEach(function(n){ if (!nodeEl[n.key]) { NODES.push(n); orbits(n); } });
  (d.edges || []).forEach(function(e){
    if (!lineEl[e.a + "|" + e.b] && !lineEl[e.b + "|" + e.a]) EDGES.push(e);
  });
  build();
  (d.nodes || []).forEach(function(n){
    if (!nodeEl[n.key]) return;
    var ring = document.createElementNS(NS, "circle");
    ring.setAttribute("class", "spawn-ring");
    ring.setAttribute("cx", n.x); ring.setAttribute("cy", n.y);
    ring.setAttribute("r", 11);
    svg.appendChild(ring);
    setTimeout(function(){ if (ring.parentNode) ring.parentNode.removeChild(ring); }, 3600);
  });
}

function edgePath(a, b){
  var mx = (a.x + b.x)/2 + (b.y - a.y)*.10;
  var my = (a.y + b.y)/2 - (b.x - a.x)*.10;
  return "M"+a.x+","+a.y+" Q"+mx+","+my+" "+b.x+","+b.y;
}

function build(){
  svg.innerHTML = "";
  nodeEl = {}; lineEl = {}; flowEl = {};
  var defs = document.createElementNS(NS, "defs");
  defs.innerHTML = '<radialGradient id="coreGlow"><stop offset="0%" stop-color="#ffffff" stop-opacity=".34"/>' +
    '<stop offset="42%" stop-color="' + accent + '" stop-opacity=".30"/>' +
    '<stop offset="100%" stop-color="' + accent + '" stop-opacity="0"/></radialGradient>';
  svg.appendChild(defs);

  EDGES.forEach(function(e){
    var p = document.createElementNS(NS, "path");
    p.setAttribute("class", "edge" + (e.cross ? " x" : ""));
    if (e.cross) p.setAttribute("stroke", accent);
    svg.appendChild(p);
    lineEl[e.a + "|" + e.b] = p;
    var fl = document.createElementNS(NS, "circle");
    fl.setAttribute("r", 1.6); fl.setAttribute("class", "flow");
    fl.setAttribute("fill", "var(--acc)");
    svg.appendChild(fl);
    flowEl[e.a + "|" + e.b] = fl;
  });

  NODES.forEach(function(n){
    var g = document.createElementNS(NS, "g");
    g.setAttribute("class", "node " + n.kind +
      (n.used ? " used" : (n.kind === "memory" ? " dim" : "")));
    // 核心球：不再用 SVG 径向渐变做光晕 —— 那个 <radialGradient> 在部分环境里
    // 会整颗盖住球身（real 渲染成了浅色圆饼）。发光交给 CSS 的 drop-shadow。
    var c = document.createElementNS(NS, "circle");
    c.setAttribute("class", "body");
    // 核心球的内联填充：CSS 那条（color-mix）在部分 Chromium 构建里会被判无效，
    // 声明一作废就没有任何 fill 落到这颗球上，实机看到的是浅色的 --n-core。
    // 内联属性优先级最高，写死深色，不再赌解析器。
    if (n.kind === "core") c.style.fill = "#141a28";
    if (n.kind === "core" || n.fresh || n.used) c.setAttribute("stroke", accent);
    g.appendChild(c);
    if (n.fresh){
      var ring = document.createElementNS(NS, "circle");
      ring.setAttribute("class", "freshring");
      ring.setAttribute("stroke", accent);
      g.appendChild(ring);
    }
    var tx = null;
    if ((n.showLabel !== false || pageMode) && (n.kind !== "memory" || n.label)){
      tx = document.createElementNS(NS, "text");
      tx.textContent = n.label || "";
      g.appendChild(tx);
    }
    g.addEventListener("mouseenter", function(){ focusOn(n); });
    g.addEventListener("mouseleave", function(){
      if (pageMode && nodeEl[selectedKey]) focusOn(nodeEl[selectedKey].n);
      else clearFocus();
    });
    g.addEventListener("click", function(){
      if (pageMode) selectNode(n.key, false, true);
      else showCard(n);
    });
    svg.appendChild(g);
    nodeEl[n.key] = {n: n, g: g, c: c, tx: tx,
                     halo: g.querySelector("circle[fill]"),
                     ring: g.querySelector(".freshring")};
  });
  paint();
}

/* ── Obsidian 式: hover 高亮邻居, 其余淡出（个人知识图谱的黄金交互） ── */
function neighbors(n){
  var set = {};
  set[n.key] = true;
  EDGES.forEach(function(e){
    if (e.a === n.key) set[e.b] = true;
    if (e.b === n.key) set[e.a] = true;
  });
  return set;
}
function focusOn(n){
  var nb = neighbors(n);
  NODES.forEach(function(o){
    var el = nodeEl[o.key];
    if (el) el.g.classList.toggle("faded", !nb[o.key]);
  });
  EDGES.forEach(function(e){
    var key = e.a + "|" + e.b;
    var p = lineEl[key];
    if (!p) return;
    var hot = e.a === n.key || e.b === n.key;
    p.classList.toggle("hot", hot);
    p.classList.toggle("dim", !hot && !e.cross);
  });
  if (!pageMode) showCard(n);
}
function clearFocus(){
  NODES.forEach(function(o){
    var el = nodeEl[o.key];
    if (el) el.g.classList.remove("faded");
  });
  EDGES.forEach(function(e){
    var p = lineEl[e.a + "|" + e.b];
    if (p){ p.classList.remove("hot"); p.classList.remove("dim"); }
  });
}

var KIND_NAMES = {core: "人设核心 · 观测者", entity: "实体", memory: "记忆事件"};
function showCard(n, notify){
  document.getElementById("dc-kind").textContent =
    (KIND_NAMES[n.kind] || n.kind) + (n.used ? " · 被用上" : "");
  document.getElementById("dc-nm").textContent = n.label || (n.kind === "memory" ? "记忆碎片" : n.key);
  document.getElementById("dc-dt").textContent = n.detail || "—";
  var row = document.getElementById("dc-sal-row");
  if (typeof n.sal === "number" && n.sal > 0){
    row.style.display = "block";
    document.getElementById("dc-sal").style.width =
      Math.max(2, Math.round(n.sal * 100)) + "%";
  } else {
    row.style.display = "none";
  }
  document.getElementById("dc-used").textContent =
    n.used ? ("被用上 " + n.timesUsed + " 次") : "尚未被引用";
  /* v6: 详情卡字段（记忆表里都有，以前没往上传）。
     时间戳统一裁到分钟 —— 库里存的是 ISO 带微秒（2026-10-29T15:56:18.964296），
     整串塞进 300px 宽的卡只会被省略号吃掉后半段，读的人要的只是"哪天几点"。 */
  function put(id, v){ document.getElementById(id).textContent =
    (v === undefined || v === null || v === "") ? "—" : String(v); }
  function ts(v){ var s = (v == null) ? "" : String(v).replace("T", " ");
    return s.length > 16 ? s.slice(0, 16) : s; }
  put("dc-sig", (typeof n.sig === "number" && n.sig > 0)
      ? Math.round(n.sig * 100) + "%" : "");
  put("dc-created", ts(n.created));
  put("dc-last", ts(n.last));
  put("dc-recall", (n.recall || n.evid)
      ? ((n.recall || 0) + (n.evid ? " · 证据 " + n.evid : "")) : "");
  put("dc-cat", n.cat);
  put("dc-emo", n.emo);
  put("dc-src", n.sid ? ("对话 " + String(n.sid).slice(0, 8)) : "");
  document.getElementById("card").style.display = "block";
  if (bridge && notify !== false) bridge.on_node_selected(n.key);
}
function hideCard(){ document.getElementById("card").style.display = "none"; }

function selectNode(key, center, notify){
  var previous = nodeEl[selectedKey], hit = nodeEl[key];
  if (previous) previous.g.classList.remove("selected");
  selectedKey = hit ? key : "";
  if (!hit){
    clearFocus(); hideCard();
    if (bridge && notify === true) bridge.on_node_selected("");
    return;
  }
  hit.g.classList.add("selected");
  focusOn(hit.n);
  showCard(hit.n, notify);
  if (center) centerSelection(hit.n);
}
document.getElementById("card-close").addEventListener("click", function(){ selectNode("", false, true); });

function centerSelection(n){
  if (VIEW.w > 700) VIEW.w = 700;
  var box = document.getElementById("card").getBoundingClientRect();
  var scale = (VIEW.w || Math.max(600, window.innerWidth)) / Math.max(1, window.innerWidth);
  var bottomCard = window.innerWidth <= 680;
  VIEW.cx = n.x + (bottomCard ? 0 : box.width * scale / 2);
  VIEW.cy = n.y + (bottomCard ? box.height * scale / 2 : 0);
  applyView();
}

/* ── 搜索定位（Obsidian 的 Ctrl+K） ── */
var searchbox = document.getElementById("searchbox");
searchbox.addEventListener("keydown", function(ev){
  if (ev.key === "Escape"){ this.value = ""; clearFocus(); return; }
  if (ev.key !== "Enter") return;
  var q = this.value.trim();
  if (!q){ clearFocus(); return; }
  var hit = null;
  for (var i = 0; i < NODES.length; i++){
    if ((NODES[i].label || "").indexOf(q) >= 0){ hit = NODES[i]; break; }
  }
  if (!hit){
    for (var j = 0; j < NODES.length; j++){
      if ((NODES[j].detail || "").indexOf(q) >= 0){ hit = NODES[j]; break; }
    }
  }
  if (hit){
    focusOn(hit);
    VIEW.cx = hit.x; VIEW.cy = hit.y;
    if (VIEW.w > 700) VIEW.w = 700;
    applyView();
  }
});

/* ── 视口：滚轮缩放 + 空白拖拽平移（对 viewBox） ── */
function applyView(){
  var w = VIEW.w || Math.max(600, window.innerWidth);
  var h = w * window.innerHeight / Math.max(1, window.innerWidth);
  if (VIEW.cx == null){
    VIEW.cx = w / 2; VIEW.cy = h / 2;   /* 首帧: 中心对准画布 */
  }
  svg.setAttribute("viewBox", (VIEW.cx - w/2) + " " + (VIEW.cy - h/2) + " " + w + " " + h);
}
svg.addEventListener("wheel", function(ev){
  ev.preventDefault();
  var old = VIEW.w || window.innerWidth;
  var w = Math.max(320, Math.min(2400, old * (ev.deltaY > 0 ? 1.12 : 0.89)));
  VIEW.w = w;
  applyView();
}, {passive:false});
window.addEventListener("resize", function(){
  if (pageMode && nodeEl[selectedKey]) centerSelection(nodeEl[selectedKey].n);
  else applyView();
});

svg.addEventListener("pointerdown", function(ev){
  var g = ev.target.closest ? ev.target.closest(".node") : null;
  if (g){
    for (var i = 0; i < NODES.length; i++){
      if (nodeEl[NODES[i].key] && nodeEl[NODES[i].key].g === g){
        if (NODES[i].kind !== "core") dragging = NODES[i];
        break;
      }
    }
    return;
  }
  dragging = {pan: true, px: ev.clientX, py: ev.clientY};
});
window.addEventListener("pointermove", function(ev){
  if (!dragging) return;
  var pt = svg.createSVGPoint();
  pt.x = ev.clientX; pt.y = ev.clientY;
  var p = pt.matrixTransform(svg.getScreenCTM().inverse());
  if (dragging.pan){
    var w = VIEW.w || window.innerWidth;
    VIEW.cx -= (ev.clientX - dragging.px) * w / Math.max(1, window.innerWidth);
    VIEW.cy -= (ev.clientY - dragging.py) * w / Math.max(1, window.innerWidth);
    dragging.px = ev.clientX; dragging.py = ev.clientY;
    applyView();
    return;
  }
  dragging.x = dragging.hx = Math.max(45, p.x);
  dragging.y = dragging.hy = Math.max(40, p.y);
  paint();
});
window.addEventListener("pointerup", function(){ dragging = null; });

/* ── 动效（定调 11 三件套, 独立页幅度收敛） ── */
function step(dt){
  clock += dt;
  var ts = clock / 1000;
  var GX = 5.0 * Math.cos(0.105 * ts);
  var GY = 3.8 * Math.sin(0.082 * ts);
  NODES.forEach(function(n){
    if (n.kind === "core"){ n.tx = n.hx; n.ty = n.hy; return; }
    n.tx = n.hx + n.ax * Math.cos(n.wx * ts + n.px) + GX;
    n.ty = n.hy + n.ay * Math.sin(n.wy * ts + n.py) + GY;
  });
  if (dragging && !dragging.pan){
    EDGES.forEach(function(e){
      var other = e.a === dragging.key ? e.b : (e.b === dragging.key ? e.a : null);
      if (!other) return;
      var o = nodeEl[other] && nodeEl[other].n;
      if (!o || o.kind === "core") return;
      o.tx += (dragging.x - dragging.hx) * 0.05;
      o.ty += (dragging.y - dragging.hy) * 0.05;
    });
  }
  var a = 1 - Math.exp(-dt / 190);
  NODES.forEach(function(n){
    if (n.kind === "core"){ n.x = n.hx; n.y = n.hy; return; }
    if (dragging && !dragging.pan && dragging.key === n.key) return;
    n.x += (n.tx - n.x) * a;
    n.y += (n.ty - n.y) * a;
  });
}

function paint(){
  var ts = clock / 1000, p = -1;
  LABEL_QUEUE.length = 0;
  if (PULSE.chain){
    p = (clock - PULSE.t0) / 2100;
    if (p > 1.8) PULSE.chain = null;
  }
  EDGES.forEach(function(e){
    var an = nodeEl[e.a], bn = nodeEl[e.b];
    if (!an || !bn) return;
    var a = an.n, b = bn.n, key = e.a + "|" + e.b;
    var ln = lineEl[key];
    if (!ln) return;
    ln.setAttribute("d", edgePath(a, b));
    var seg = -1;
    if (PULSE.chain){
      for (var i = 0; i < PULSE.chain.length - 1; i++){
        var x = PULSE.chain[i], y = PULSE.chain[i + 1];
        if ((x === e.a && y === e.b) || (x === e.b && y === e.a)){ seg = i; break; }
      }
    }
    var nseg = PULSE.chain ? (PULSE.chain.length - 1) : 1;
    var hot = seg >= 0 && p >= seg / nseg - 0.05 && p <= seg / nseg + 0.6;
    ln.classList.toggle("hl", hot || HL[key] === true);
    var fl = flowEl[key];
    if (fl){
      var ph0 = (hash32(key) % 628) / 100;
      var q = ((ts * 0.11 * (e.cross ? 0.7 : 1) + ph0) % 1);
      fl.setAttribute("cx", a.x + (b.x - a.x) * q);
      fl.setAttribute("cy", a.y + (b.y - a.y) * q);
      var base = e.cross ? 0.30 : 0.13;
      fl.setAttribute("opacity",
        hot ? 0.95 : (base + 0.09 * Math.sin(ts * 1.6 + ph0)));
    }
  });
  NODES.forEach(function(n){
    var el = nodeEl[n.key];
    var grow = n.fresh ? Math.min(1, Math.max(0.15, (clock - 200) / 1100)) : 1;
    var breath = 1 + 0.032 * Math.sin(ts * 0.9 + n.px);
    var r = n.r * (n.fresh ? grow : 1) * breath;
    if (n.kind === "core") r = 22 * breath;
    el.c.setAttribute("cx", n.x); el.c.setAttribute("cy", n.y);
    el.c.setAttribute("r", r);
    if (el.halo){ el.halo.setAttribute("cx", n.x); el.halo.setAttribute("cy", n.y); }
    if (el.ring){
      var ph = ((clock / 2600) % 1);
      el.ring.setAttribute("cx", n.x); el.ring.setAttribute("cy", n.y);
      el.ring.setAttribute("r", (r + 3 + ph * 9).toFixed(2));
      el.ring.setAttribute("opacity", (0.85 * (1 - ph)).toFixed(3));
    }
    if (el.tx){
      el.tx.setAttribute("x", n.x);
      LABEL_QUEUE.push({el: el.tx, x: n.x, y: n.y + r + 15});
    }
    var on = PULSE.chain ? (PULSE.chain.indexOf(n.key) >= 0 && p >= 0 && p < 1.2) : false;
    el.g.classList.toggle("flash", on);
  });
  placeLabels();
  applyView();
}

/* 标签避让：实体标签互相压住时往下错行。
   现场：「对方发」和「小人」两个 4 字标签叠成一片，谁也读不出。
   画布最多 48 个节点、真正带字的不到 10 个，这层 O(n²) 直接跑。 */
function placeLabels(){
  var placed = [];
  LABEL_QUEUE.sort(function(a, b){ return a.y - b.y; });
  for (var i = 0; i < LABEL_QUEUE.length; i++){
    var L = LABEL_QUEUE[i];
    var w = ((L.el.textContent || "").length || 2) * 11 + 4;   // 11px 字号的粗估
    var y = L.y;
    for (var k = 0; k < 3; k++){
      var hit = false;
      for (var j = 0; j < placed.length; j++){
        var q = placed[j];
        if (Math.abs(q.y - y) < 14 && Math.abs(q.x - L.x) < (q.w + w) / 2) { hit = true; break; }
      }
      if (!hit) break;
      y += 14;
    }
    L.el.setAttribute("y", y.toFixed(1));
    placed.push({x: L.x, y: y, w: w});
  }
}

var last = 0;
function loop(ts){
  requestAnimationFrame(loop);
  if (!running || document.hidden){ last = 0; return; }
  if (!last) last = ts;
  var dt = Math.min(48, ts - last); last = ts;
  step(dt);
  paint();
  if (clock > PULSE.next && NODES.length) firePulse();
}

function firePulse(){
  var r = rng((Math.floor(clock) * 2654435761) >>> 0);
  var chain = ["core"], cur = "core";
  var steps = 2 + Math.floor(r() * 2);
  for (var s = 0; s < steps; s++){
    var cand = EDGES.filter(function(e){ return e.a === cur || e.b === cur; });
    if (!cand.length) break;
    var pick = cand[Math.floor(r() * cand.length)];
    cur = pick.a === cur ? pick.b : pick.a;
    if (chain.indexOf(cur) >= 0) break;
    chain.push(cur);
  }
  if (chain.length > 1){ PULSE.chain = chain; PULSE.t0 = clock; }
  PULSE.next = clock + 5000 + r() * 3200;
}

function highlight(id, on){
  EDGES.forEach(function(e){
    if (e.a === id || e.b === id){
      HL[e.a + "|" + e.b] = on;
      var other = e.a === id ? e.b : e.a;
      if (nodeEl[other]) nodeEl[other].g.classList.toggle("hl", on);
    }
  });
}

/* Python → JS 的入口（bridge._push 用 runJavaScript 调） */
function bridgeGraphicFull(s){ applyFull(JSON.parse(s)); }
function applyGraphicDelta(s){ applyDelta(JSON.parse(s)); }
function setRunningState(s){ running = (s === "true"); }
function bridgeSelectNode(key){ selectNode(key, true, false); }

if (typeof QWebChannel !== "undefined" && typeof qt !== "undefined"){
  new QWebChannel(qt.webChannelTransport, function(ch){
    bridge = ch.objects.bridge;
  });
}
applyView();
requestAnimationFrame(loop);
</script></body></html>
"""



def _page_html(page_mode: bool = False) -> str:
    """页面成品：把用户的字号设置烘进模板。每次 setHtml 现算 —— 比常量版
    多一次函数调用，换"设置里那格字号到得了星图里的每一个字"。"""
    from .styles import chat_font_px
    # v2(2026-11-01): 随包文楷以 @font-face 进页面 —— setHtml 的 baseUrl 指到
    # 字体目录(见 _apply_page), file: 同源放行。缺盘时占位符为空串, 回落系统
    # 楷体/雅黑链, 星图照常出图（与 Qt 侧 fonts.register_bundled_fonts 同一清单）。
    from .fonts import font_dir
    d = font_dir()
    face = ""
    regular, medium = d / "LXGWWenKaiLite-Regular.ttf", d / "LXGWWenKaiLite-Medium.ttf"
    if regular.is_file():
        face = ("@font-face{font-family:'LXGW WenKai Lite';font-weight:normal;"
                f"src:url('{regular.as_uri()}');}}")
        if medium.is_file():
            face += ("@font-face{font-family:'LXGW WenKai Lite';font-weight:600;"
                     f"src:url('{medium.as_uri()}');}}")
    return (_PAGE_TEMPLATE
            .replace("__FONT_FACE__", face)
            .replace("__BODY_CLASS__", "page" if page_mode else "")
            .replace("__FS_LABEL__", str(chat_font_px(11)))
            .replace("__FS_CARD__", str(chat_font_px(12)))
            .replace("__FS_KIND__", str(chat_font_px(10)))
            .replace("__FS_NAME__", str(chat_font_px(14)))
            .replace("__FS_STATS__", str(chat_font_px(11)))
            .replace("__FS_TITLE__", str(chat_font_px(12)))
            .replace("__FS_LEGEND__", str(chat_font_px(9))))


class _Bridge(QObject):
    """数据桥。Python→JS 走 runJavaScript（页面加载后开闸，之前积压）；
    JS→Python 走 QWebChannel 槽（只有 node_selected 一条回程事件）。

    时序收口都在这里：页面加载完成的早晚不可假设，把"先有数据还是先有页面"
    的次序问题关在积压-补推这一对方法里。
    """

    node_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending_full: str | None = None
        self._pending_delta: str | None = None
        self._run_js = None            # 由 canvas 在 loadFinished 后注入
        self._channel_ready = False    # JS 侧 QWebChannel 握手完成

    # ── JS → Python（Qt 槽） ──

    @pyqtSlot()
    def view_ready(self):
        """JS 端 QWebChannel 握手完成 —— 从此 node_selected 事件可以回来"""
        self._channel_ready = True

    @pyqtSlot(str)
    def on_node_selected(self, key: str):
        """JS → Python 的回程事件。⚠️ 名字不能与上面的信号同名 ——
        类字典里方法定义会覆盖信号描述符，connect 时就是 'function' has no
        connect（本次实测）。JS 侧调的也是这个名字。"""
        self.node_selected.emit(key)

    # ── Python → JS ──

    def _push(self, js_fn: str, arg: str):
        if self._run_js is not None:
            self._run_js(f"{js_fn}({json.dumps(arg)});")

    def python_load(self, payload: dict):
        s = json.dumps(payload, ensure_ascii=False)
        if self._run_js is None:
            self._pending_full = s
        else:
            self._push("bridgeGraphicFull", s)

    def python_delta(self, payload: dict):
        s = json.dumps(payload, ensure_ascii=False)
        if self._run_js is None:
            self._pending_delta = s
        else:
            self._push("applyGraphicDelta", s)

    def python_running(self, on: bool):
        if self._run_js is not None:
            self._push("setRunningState", "true" if on else "false")


    def flush_pending(self):
        """loadFinished 时调：JS 就绪，把积压的图补出去（full 优先于 delta）。"""
        self._run_js = self._run_js          # 占位说明：真正的注入在 canvas 里
        if self._pending_full is not None:
            self._push("bridgeGraphicFull", self._pending_full)
            self._pending_full = None
        elif self._pending_delta is not None:
            self._push("applyGraphicDelta", self._pending_delta)
            self._pending_delta = None
        self._push("setRunningState", "true")


class GraphCanvas(QWidget):
    """记忆星图画布。`db_path` 缺省走项目库（与 graph_panel 同口径）。

    `enable_view=None` 时按平台自决：offscreen（测试）不建真视图 —— Chromium
    子进程太重，而桥与载荷逻辑全部可以脱离视图单测。生产（windows）默认建。
    """

    node_selected = pyqtSignal(str)
    graph_changed = pyqtSignal(object)
    view_failed = pyqtSignal()

    def __init__(self, db_path=None, persona: str | None = None,
                 parent=None, enable_view: bool | None = None,
                 all_personas: list[str] | None = None,
                 page_mode: bool = False):
        super().__init__(parent)
        self._db_path = db_path if db_path is not None else _default_db_path()
        self._persona = persona
        self._owner_id = None
        self._data = kg.GraphData()
        self._focused_key = ""
        self._rendered_keys = set()
        self._all_personas = all_personas
        # v2 批 N6: page_mode=True = 深空星仪独立页(搜索/统计/固定信息卡全套 HUD);
        # False = 主窗氛围底的紧凑形态(星图是背景, HUD 让位给聊天)。
        self._page_mode = bool(page_mode)
        self._bridge = _Bridge(self)
        self._bridge.node_selected.connect(self._on_node_selected)
        self._current_keys: set[str] = set()
        self._current_pos: dict = {}
        self._placeholder = None
        self._view = None
        self._view_failed = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if enable_view is None:
            enable_view = WEBENGINE_AVAILABLE and \
                QGuiApplication.platformName() != "offscreen"
        if enable_view:
            self._ensure_view()
        else:
            self._placeholder = _Placeholder(self)
            lay.addWidget(self._placeholder)

    # ── 视图 ──

    def _ensure_view(self):
        """真建 QWebEngineView。占位态才能调（只此一次）。"""
        if self._view is not None or not WEBENGINE_AVAILABLE:
            return
        from PyQt6.QtWebChannel import QWebChannel

        if self._placeholder is not None:
            self.layout().removeWidget(self._placeholder)
            self._placeholder.deleteLater()
            self._placeholder = None

        view = QWebEngineView(self)
        view.setMinimumWidth(1)    # 同上: 0 是"未设置", 1 才是真约束
        page = view.page()
        # ⚠️ 不设这句整块画布是**白纸**：body 的 background:transparent 管不过
        # Chromium 的默认页底色（本次实机抓屏抓出来的）。透明 = 透出主窗的
        # 令牌深底 + 点阵网格。
        page.setBackgroundColor(Qt.GlobalColor.transparent)
        channel = QWebChannel(page)
        channel.registerObject("bridge", self._bridge)
        page.setWebChannel(channel)
        page.loadFinished.connect(self._on_load_finished)
        # v2: baseUrl 指到字体目录 —— setHtml 的默认 about:blank 源**不放行**
        # file: 子资源, @font-face 会被静默拦掉(Chromium 安全模型), 页面就
        # 悄悄回落系统字体。指向字体目录 = file: 同源, @font-face 生效。
        from PyQt6.QtCore import QUrl
        from .fonts import font_dir
        page.setHtml(_page_html(self._page_mode),
                    QUrl.fromLocalFile(str(font_dir()) + "/"))
        self._view = view
        self.layout().addWidget(view)

    def _on_load_finished(self, ok: bool):
        if self._view is None:
            return
        if not ok:
            self._view_failed = True
            self.view_failed.emit()
            return
        self._bridge._run_js = lambda code: self._view.page().runJavaScript(code)
        self._bridge.flush_pending()
        self._bridge._push("bridgeSelectNode", self._focused_key)

    def has_view(self) -> bool:
        return self._view is not None and not self._view_failed

    def ensure_view(self):
        """占位 → 真视图的升级口（main_window 在需要时调）。"""
        self._ensure_view()

    # ── 数据 ──

    def set_persona(self, name: str, *, owner_id=None):
        """整图切换（定调 3）：换人设 = 换一整张图，不留上一张的任何东西。"""
        self._persona = name
        self._owner_id = owner_id
        self._focused_key = ""
        self._current_keys = set()
        self._current_pos = {}
        self._bridge._pending_full = None
        self._bridge._pending_delta = None
        self.refresh()

    def _on_node_selected(self, key: str):
        if key and self._page_mode and key not in self._rendered_keys:
            return
        self._focused_key = key
        self.node_selected.emit(key)

    def focus_node(self, key: str):
        if key and self._data.node(key) is None:
            return
        self._focused_key = key
        if key and key not in self._rendered_keys:
            self._render_graph(self._data)
        elif self._view is not None:
            self._bridge._push("bridgeSelectNode", key)

    def resizeEvent(self, event):  # noqa: N802 - Qt 命名
        """画布宽显著变化（如星图窗从 640 默认尺寸撑到真实尺寸）→ 重排一次。

        力导向坐标绑定"布局那一刻的画布宽"——星图窗构造时 widget 还是 640×480
        默认尺寸, show 后撑到 1280, 不重排就是 N6 实测的"节点挤在左上四分之一"。
        阈值 40px 吸收拖拽窗口时的连续 resize; 单发脉冲防重入。
        """
        super().resizeEvent(event)
        w = self.width()
        if self._view is not None and abs(w - getattr(self, "_layout_w", 0)) > 40                 and not getattr(self, "_relayout_pending", False):
            self._relayout_pending = True
            QTimer.singleShot(0, self._relayout_now)

    def _relayout_now(self):
        self._relayout_pending = False
        self._layout_w = self._canvas_w()
        self.refresh()

    def refresh(self):
        """从库全量重推（含布局）。打开/切角色/手动刷走这条路。

        **先筛再布局**：只把要画的节点交给布局算法。拿 127 个算完再筛到 48，
        空出来的位置不会重新分配，画面会中间挤、四周空。
        """
        data = self._load_graph() or kg.GraphData()
        self._data = data
        self._current_keys = {n.key for n in data.nodes}
        self._render_graph(data)
        self.graph_changed.emit(data)

    def _render_graph(self, data):
        keep = pick_nodes(data)
        if self._focused_key not in self._current_keys:
            self._focused_key = ""
        elif self._focused_key not in keep:
            candidates = [n for n in data.nodes if n.key in keep and n.kind != kg.KIND_CORE]
            if len(keep) >= MAX_CANVAS_NODES and candidates:
                keep.remove(min(candidates, key=lambda n: (n.weight, n.key)).key)
            keep.add(self._focused_key)
        view = subset_graph(data, keep)
        self._rendered_keys = keep
        positions = kg.layout(view, self._canvas_w(), self._canvas_h())
        self._layout_w = self._canvas_w()      # 布局绑定的画布宽(resize 重排判据)
        self._current_pos = positions
        self._bridge.python_load(self._payload(view, positions))
        if self._focused_key:
            self._bridge._push("bridgeSelectNode", self._focused_key)

    def grow(self):
        """增量生长（定调 2）：库里长出新记忆 → 新节点带呼吸环进场，
        老节点连位置带轨道一律不动 —— 不重算全图。"""
        data = self._load_graph()
        if data is None:
            return
        if not ({n.key for n in data.nodes} - self._current_keys):
            return                      # 没有新东西，别折腾画面
        view = subset_graph(data, pick_nodes(data))
        full = kg.layout(view, self._canvas_w(), self._canvas_h())
        new_pos, fresh = diff_positions(self._current_pos, view, full)
        if not fresh:
            return
        self._current_keys = {n.key for n in data.nodes}
        self._current_pos.update(new_pos)
        payload = self._payload(data, self._current_pos, fresh_keys=fresh)
        keep = set(fresh)
        self._bridge.python_delta({
            "nodes": [n for n in payload["nodes"] if n["key"] in keep],
            "edges": [e for e in payload["edges"]
                      if e["a"] in keep or e["b"] in keep],
        })

    def set_running(self, on: bool):
        """定调 11 ③：后台全停，一点 CPU 都不占。hideEvent/showEvent 各推一次。"""
        self._bridge.python_running(on)



    # ── 内部 ──

    def _canvas_w(self) -> float:
        return float(max(400, self.width()))

    def _canvas_h(self) -> float:
        return float(max(360, self.height()))

    def _load_graph(self) -> kg.GraphData | None:
        try:
            if self._persona:
                return kg.build_graph(self._db_path, [self._persona],
                                      all_personas=self._all_personas, owner_id=self._owner_id)
            return kg.build_graph(self._db_path,
                                  all_personas=self._all_personas)
        except Exception:
            return None

    def _payload(self, data: kg.GraphData, positions: dict,
                 fresh_keys=()) -> dict:
        from .styles import resolved_tokens
        t = resolved_tokens()
        accent = t["primary"] if "primary" in t else "#6f7bff"
        bg = t["bg_start"] if "bg_start" in t else "#0e1014"
        payload = payload_from_graph(data, positions, accent=accent, bg=bg,
                                     persona=self._persona or "",
                                     fresh_keys=fresh_keys)
        payload["mode"] = t["mode"]     # v2: 页面按模式切墨阶(纸窗=ink)
        return payload


class _Placeholder(QWidget):
    """offscreen/缺 WebEngine 时的占位。只印一行说明，不假装是星图。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        from .styles import apply_px_font
        lay = QVBoxLayout(self)
        lab = QLabel("记忆星图（此环境未启用视图组件）")
        lab.setObjectName("GraphPlaceholder")
        apply_px_font(lab, 13, "sans")
        # 内联表必须 #objectName 限定（test_non_contract_inline_sheets_are_name_scoped）
        lab.setStyleSheet(
            "#GraphPlaceholder { color: rgba(232,236,242,.35);"
            " background: transparent; border: none; }")
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # ⚠️ 必须 1 不是 0: setMinimumWidth(0) 是"未设置", 布局回落
        # minimumSizeHint(322px), 窗口被撑住缩不下去(resize 断点门禁实测)
        lab.setMinimumWidth(1)     # 窄窗不许被占位文字撑住
        lay.addWidget(lab)


def _default_db_path():
    """与 graph_panel 同口径：项目库优先，只读观察面不去临时目录。"""
    from .graph_panel import _default_db_path
    return _default_db_path()
