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

from PyQt6.QtCore import QObject, Qt, pyqtSignal, pyqtSlot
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
except ImportError:
    QWebEngineView = None
    WEBENGINE_AVAILABLE = False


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
            "showLabel": n.kind != kg.KIND_MEMORY,
            "detail": n.detail or "",
            "sal": round(float(getattr(n, "weight", 0.0) or 0.0), 2),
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
  html,body{margin:0;height:100%;overflow:hidden;background:transparent;
    font-family:"LXGW WenKai Lite","LXGW WenKai","KaiTi","Microsoft YaHei UI","Microsoft YaHei",sans-serif}
  svg.map{width:100%;height:100%;display:block}
  :root{--n-fill:#171a21;--n-stroke:rgba(255,255,255,.16);--n-ent-stroke:rgba(255,255,255,.34);--n-mem-stroke:rgba(255,255,255,.15);--n-mem-fill:rgba(23,26,33,.92);--ink:rgba(232,236,242,.78);--ink-dim:rgba(232,236,242,.38);--edge:rgba(255,255,255,.14);--card-bg:rgba(14,16,20,.96);--card-line:rgba(255,255,255,.14);--card-ink:#e8ecf2;--card-k:#5d6673;--card-dt:#9aa4b2;--head-ink:#efeaf8;--meta-ink:#8e96a4;--flow:#fff;--dot:rgba(255,255,255,.045);--nebula:rgba(111,123,255,.13);--warm:rgba(223,180,49,.05)}
  /* 纸窗墨阶（payload.mode=light 时挂到 body）: 墨色节点/连线/字 */
  body.ink{--n-fill:#33302a;--n-stroke:rgba(51,48,42,.30);--n-ent-stroke:rgba(51,48,42,.55);--n-mem-stroke:rgba(51,48,42,.22);--n-mem-fill:rgba(51,48,42,.16);--ink:rgba(51,48,42,.66);--ink-dim:rgba(51,48,42,.30);--edge:rgba(51,48,42,.16);--card-bg:rgba(253,251,244,.96);--card-line:rgba(64,60,48,.16);--card-ink:#33302a;--card-k:#8a8168;--card-dt:#6a6252;--head-ink:#33302a;--meta-ink:#8a8168;--flow:#4a56a0;--dot:rgba(51,48,42,.05);--nebula:rgba(214,236,240,.50);--warm:rgba(240,220,170,.35)}
  .edge{stroke:var(--edge);stroke-width:1.2;stroke-linecap:round}
  .edge.x{stroke-dasharray:5 4}
  .edge.hl{stroke-width:2}
  .flow{fill:var(--flow)}
  .node text{fill:var(--ink);font-size:__FS_LABEL__px;text-anchor:middle;pointer-events:none}
  .node.dim text{fill:var(--ink-dim)}
  /* 三档描边：核心最亮、实体次之、记忆最暗 —— 层次不能只靠大小，
     48 个节点里有一半是记忆，它们必须退到背景里去 */
  .node circle.body{fill:var(--n-fill);stroke:var(--n-stroke);stroke-width:1}
  .node.entity circle.body{stroke:var(--n-ent-stroke)}
  .node.memory circle.body{stroke:var(--n-mem-stroke);fill:var(--n-mem-fill)}
  .node.core circle.body{stroke-width:1.6}
  .node.used circle.body{stroke-width:1.6}
  .node circle.freshring{fill:none;stroke-width:1.5}
  .node{cursor:grab}
  /* v2 满幅适配: 左缘让开图标栏(56px+边距), 底部让开状态条浮层 */
  #card{position:absolute;left:84px;bottom:44px;max-width:320px;display:none;
    background:var(--card-bg);border:1px solid var(--card-line);
    border-radius:14px;padding:13px 15px;color:var(--card-ink);font-size:__FS_CARD__px;line-height:1.6}
  #card .k{color:var(--card-k);font-size:__FS_KIND__px;letter-spacing:.14em;margin-bottom:4px}
  #card .nm{font-size:__FS_NAME__px;font-weight:600}
  /* 显著度条: 0.04 就是一条几乎看不见的细线 —— 诚实的信息设计(计划书 §1.6) */
  #card .sal{height:3px;border-radius:2px;background:var(--n-stroke);margin-top:8px;overflow:hidden}
  #card .sal i{display:block;height:100%;border-radius:2px;background:var(--accent)}
  #card .dt{color:var(--card-dt);margin-top:6px;max-height:120px;overflow:hidden}
  #stats{position:absolute;left:170px;top:16px;color:var(--meta-ink);font-size:__FS_STATS__px;
    letter-spacing:.06em}
  #maphead{position:absolute;left:84px;top:10px;font-weight:600;
    color:var(--head-ink);font-size:__FS_TITLE__px;letter-spacing:.2em}
  /* v2: 图例挪到左列(右缘是对话柱浮层, 会盖住) */
  #legend{position:absolute;left:84px;top:40px;display:flex;gap:14px;
    color:var(--meta-ink);font-size:__FS_LEGEND__px;align-items:center}
  #legend i{display:inline-block;width:8px;height:8px;border-radius:50%;
    margin-right:4px;border:1.5px solid var(--n-stroke);vertical-align:-1px}
  #legend i.c{border-color:__ACCENT__;}
  #legend i.u{background:var(--ink-dim);border-color:var(--n-ent-stroke)}
  #legend i.x{border:none;width:14px;height:0;border-top:2px dashed var(--n-ent-stroke);
    border-radius:0;vertical-align:2px}
  body{background-image:radial-gradient(var(--dot) 1px, transparent 1px);
    background-size:24px 24px}
  /* ── v2 氛围层（计划书 §3.4）: 星云水洗 / 轨道环 / 脉冲星 / 聚焦语义 ── */
  body::before{content:"";position:absolute;inset:0;pointer-events:none;
    background:radial-gradient(640px 480px at 16% 14%, var(--nebula), transparent 70%),
               radial-gradient(540px 440px at 76% 84%, var(--warm), transparent 72%)}
  .orbitG ellipse{fill:none;stroke:var(--edge);stroke-width:1;stroke-dasharray:2 7;
    transform-box:fill-box;transform-origin:center;animation:orbitSpin 64s linear infinite}
  @keyframes orbitSpin{to{transform:rotate(360deg)}}
  /* 脉冲星: 新记忆写入时的扩散环(3.2s 一次, 走 CSS——它是一次性演出,
     与定调 11 "呼吸环不许 CSS"不冲突: 那条管的是持续动效的时钟源) */
  .spawn-ring{fill:none;stroke:var(--accent);stroke-opacity:.6;stroke-width:1.5;
    transform-box:fill-box;transform-origin:center;animation:spawnRing 3.2s ease-out forwards}
  @keyframes spawnRing{0%{transform:scale(.35);opacity:.75}70%,100%{transform:scale(2.3);opacity:0}}
  /* 聚焦语义(三档): 星图主=全亮 / 均衡=微退 / 聊天主=虚化退底 */
  body.focus-chat .map{opacity:.5;filter:blur(2px)}
  body.focus-chat #maphead,body.focus-chat #stats,body.focus-chat #legend{opacity:.35}
  body.focus-even .map{opacity:.78}
</style></head><body>
<svg class="map" id="svg"></svg>
<div id="maphead">记 忆 星 图</div>
<div id="stats"></div>
<div id="legend">
  <span><i class="c"></i>核心</span>
  <span><i></i>实体</span>
  <span><i class="u"></i>记忆 · 亮</span>
  <span><i></i>记忆 · 暗</span>
  <span><i class="x"></i>跨人设边</span>
</div>
<div id="card"><div class="k" id="dc-kind"></div><div class="nm" id="dc-nm"></div>
  <div class="dt" id="dc-dt"></div>
  <div class="sal" id="dc-sal-row" style="display:none"><i id="dc-sal"></i></div></div>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<script>
"use strict";
var NS = "http://www.w3.org/2000/svg";
var svg = document.getElementById("svg");
var NODES = [], EDGES = [];
var nodeEl = {}, lineEl = {}, flowEl = {};
var clock = 0, running = true, dragging = null;
var PULSE = {chain: null, t0: 0, next: 1100};
var HL = {}, accent = "#6f7bff";
var bridge = null;

/* 稳定的伪随机：同一节点永远拿到同一条轨道，重开窗口不换舞步 */
function hash32(s){ var h = 2166136261;
  for (var i = 0; i < s.length; i++){ h ^= s.charCodeAt(i); h = (h * 16777619) >>> 0; }
  return h; }
function rng(seed){ return function(){
  seed = (seed + 0x6D2B79F5) >>> 0;
  var t = seed; t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

/* Lissajous 轨道参数：周期 21–42s、摆幅 6–19px（定调 11 的数值即规格）。
   hx/hy 在这里落定 —— 没有它们 step() 第一步就是 NaN。 */
function orbits(n){
  n.hx = n.x; n.hy = n.y;
  var r = rng(hash32(n.key));
  var period = 21 + r() * 21;
  n.wx = 6.2832 / period;  n.wy = 6.2832 / (period * (0.8 + r() * 0.4));
  n.ax = 6 + r() * 13;     n.ay = 6 + r() * 13;
  n.px = r() * 6.2832;     n.py = r() * 6.2832;
  n.x = n.hx; n.y = n.hy;
}

function applyFull(d){
  accent = d.accent || accent;
  if (d.mode !== undefined){
    document.body.classList.toggle("ink", d.mode === "light");
  }
  NODES = d.nodes.slice(); EDGES = d.edges.slice();
  NODES.forEach(orbits);
  build();
  var s = d.stats || {};
  document.getElementById("stats").textContent =
    (d.persona || "") + " · 记忆 " + (s.memories != null ? s.memories : NODES.length) +
    (s.cross_edges ? " · 跨人设 " + s.cross_edges : "");
  document.documentElement.style.setProperty("--accent", accent);
  document.querySelectorAll("#legend i.c").forEach(function(el){
    el.style.borderColor = accent; });
  hideCard();
}

function applyDelta(d){
  /* 增量：新节点落位后补建 DOM —— 老节点的轨道参数、位置一律不动 */
  (d.nodes || []).forEach(function(n){ if (!nodeEl[n.key]) { NODES.push(n); orbits(n); } });
  (d.edges || []).forEach(function(e){
    if (!lineEl[e.a + "|" + e.b] && !lineEl[e.b + "|" + e.a]) EDGES.push(e);
  });
  build();
  /* v2 脉冲星: 新写入的记忆在落位处扩散一圈(3.2s) —— "正在生长"看得见 */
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

function build(){
  svg.innerHTML = "";
  nodeEl = {}; lineEl = {}; flowEl = {};
  var defs = document.createElementNS(NS, "defs");
  defs.innerHTML = '<radialGradient id="coreGlow"><stop offset="0%" stop-color="#ffffff" stop-opacity=".9"/>' +
    '<stop offset="45%" stop-color="' + accent + '" stop-opacity=".5"/>' +
    '<stop offset="100%" stop-color="' + accent + '" stop-opacity="0"/></radialGradient>';
  svg.appendChild(defs);

  EDGES.forEach(function(e){
    var ln = document.createElementNS(NS, "line");
    ln.setAttribute("class", "edge" + (e.cross ? " x" : ""));
    if (e.cross) ln.setAttribute("stroke", accent);
    svg.appendChild(ln);
    lineEl[e.a + "|" + e.b] = ln;
    var fl = document.createElementNS(NS, "circle");
    fl.setAttribute("r", 1.6); fl.setAttribute("class", "flow");
    svg.appendChild(fl);
    flowEl[e.a + "|" + e.b] = fl;
  });

  /* v2 轨道环: 围绕核心的椭圆虚线慢转(64s/圈) —— 静置时的"仪器感"来源。
     静态旋转烘进 g 的 transform(CSS 动画只转椭圆自身, 两者不打架),
     核心不漂移(step() 里 kind==="core" 恒在 hx,hy), 建一次即可。 */
  var coreN = null;
  for (var ci = 0; ci < NODES.length; ci++){
    if (NODES[ci].kind === "core"){ coreN = NODES[ci]; break; }
  }
  if (coreN){
    var og = document.createElementNS(NS, "g");
    og.setAttribute("class", "orbitG");
    og.setAttribute("transform", "rotate(-18 " + coreN.x + " " + coreN.y + ")");
    var oe = document.createElementNS(NS, "ellipse");
    oe.setAttribute("cx", coreN.x); oe.setAttribute("cy", coreN.y);
    oe.setAttribute("rx", 118); oe.setAttribute("ry", 76);
    og.appendChild(oe);
    svg.appendChild(og);
  }
  NODES.forEach(function(n){
    var g = document.createElementNS(NS, "g");
    g.setAttribute("class", "node " + n.kind +
      (n.used ? " used" : (n.kind === "memory" ? " dim" : "")));
    if (n.kind === "core"){
      var halo = document.createElementNS(NS, "circle");
      halo.setAttribute("r", 40); halo.setAttribute("fill", "url(#coreGlow)");
      g.appendChild(halo);
    }
    var c = document.createElementNS(NS, "circle");
    c.setAttribute("class", "body");
    if (n.kind === "core" || n.fresh || n.used) c.setAttribute("stroke", accent);
    g.appendChild(c);
    if (n.fresh){
      var ring = document.createElementNS(NS, "circle");
      ring.setAttribute("class", "freshring");
      ring.setAttribute("stroke", accent);
      g.appendChild(ring);
    }
    var tx = null;
    if (n.showLabel !== false){
      tx = document.createElementNS(NS, "text");
      tx.textContent = n.label || "";
      g.appendChild(tx);
    }
    g.addEventListener("mouseenter", function(){ highlight(n.key, true); });
    g.addEventListener("mouseleave", function(){ highlight(n.key, false); });
    g.addEventListener("click", function(){ showCard(n); });
    svg.appendChild(g);
    nodeEl[n.key] = {n: n, g: g, c: c, tx: tx,
                     halo: g.querySelector("circle[fill]"),
                     ring: g.querySelector(".freshring")};
  });
  paint();
}

/* ── 动效（数值即规格，见定调 11 / d-v3-motion.mp4） ─────────────────── */

function step(dt){
  clock += dt;
  var ts = clock / 1000;
  var GX = 7.0 * Math.cos(0.105 * ts);
  var GY = 5.2 * Math.sin(0.082 * ts);
  NODES.forEach(function(n){
    if (n.kind === "core"){ n.tx = n.hx; n.ty = n.hy; return; }
    n.tx = n.hx + n.ax * Math.cos(n.wx * ts + n.px) + GX;
    n.ty = n.hy + n.ay * Math.sin(n.wy * ts + n.py) + GY;
  });
  if (dragging){
    EDGES.forEach(function(e){
      var other = e.a === dragging.key ? e.b : (e.b === dragging.key ? e.a : null);
      if (!other) return;
      var o = nodeEl[other] && nodeEl[other].n;
      if (!o || o.kind === "core") return;
      o.tx += (dragging.x - dragging.hx) * 0.05;
      o.ty += (dragging.y - dragging.hy) * 0.05;
    });
  }
  /* 一阶指数平滑：无过冲、无振铃、帧率无关 —— 顺的根在这里（不许二阶弹簧） */
  var a = 1 - Math.exp(-dt / 190);
  NODES.forEach(function(n){
    if (n.kind === "core"){ n.x = n.hx; n.y = n.hy; return; }
    if (dragging && dragging.key === n.key) return;
    n.x += (n.tx - n.x) * a;
    n.y += (n.ty - n.y) * a;
  });
}

function paint(){
  var ts = clock / 1000, p = -1;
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
    ln.setAttribute("x1", a.x); ln.setAttribute("y1", a.y);
    ln.setAttribute("x2", b.x); ln.setAttribute("y2", b.y);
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
    el.c.setAttribute("cx", n.x); el.c.setAttribute("cy", n.y);
    el.c.setAttribute("r", r);
    if (el.halo){ el.halo.setAttribute("cx", n.x); el.halo.setAttribute("cy", n.y); }
    if (el.ring){
      /* 呼吸环 JS 驱动：与整体刷新同步，不会有 CSS 动画的错帧（定调 11 配套） */
      var ph = ((clock / 2600) % 1);
      el.ring.setAttribute("cx", n.x); el.ring.setAttribute("cy", n.y);
      el.ring.setAttribute("r", (r + 3 + ph * 9).toFixed(2));
      el.ring.setAttribute("opacity", (0.85 * (1 - ph)).toFixed(3));
    }
    if (el.tx){ el.tx.setAttribute("x", n.x); el.tx.setAttribute("y", n.y + r + 15); }
    var on = PULSE.chain ? (PULSE.chain.indexOf(n.key) >= 0 && p >= 0 && p < 1.2) : false;
    el.g.classList.toggle("flash", on);
  });
}

var last = 0;
function loop(ts){
  requestAnimationFrame(loop);
  /* 定调 11 ③：document.hidden 一路兜底 —— Qt 侧 hideEvent 再推一次双保险 */
  if (!running || document.hidden){ last = 0; return; }
  if (!last) last = ts;
  var dt = Math.min(48, ts - last); last = ts;
  step(dt);
  paint();
  if (clock > PULSE.next && NODES.length) firePulse();
}

/* 记忆脉冲：随机唤醒一条记忆链，从核心一路点亮出去（5–8.2s） */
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

var KIND_NAMES = {core: "人设核心 · 观测者", entity: "实体", memory: "记忆事件"};
function showCard(n){
  document.getElementById("dc-kind").textContent =
    (KIND_NAMES[n.kind] || n.kind) + (n.used ? " · 被用上" : "");
  document.getElementById("dc-nm").textContent = n.label || n.key;
  document.getElementById("dc-dt").textContent = n.detail || "—";
  var row = document.getElementById("dc-sal-row");
  if (typeof n.sal === "number" && n.sal > 0){
    row.style.display = "block";
    document.getElementById("dc-sal").style.width =
      Math.max(2, Math.round(n.sal * 100)) + "%";
  } else {
    row.style.display = "none";
  }
  document.getElementById("card").style.display = "block";
  if (bridge) bridge.on_node_selected(n.key);
}
function hideCard(){ document.getElementById("card").style.display = "none"; }

/* 拖拽（邻居轻轻带一下的牵连感沿用 mockup） */
svg.addEventListener("pointermove", function(ev){
  if (!dragging) return;
  var pt = svg.createSVGPoint();
  pt.x = ev.clientX; pt.y = ev.clientY;
  var p = pt.matrixTransform(svg.getScreenCTM().inverse());
  dragging.x = dragging.hx = Math.max(45, p.x);
  dragging.y = dragging.hy = Math.max(40, p.y);
  paint();
});
window.addEventListener("pointerup", function(){ dragging = null; });
svg.addEventListener("pointerdown", function(ev){
  var g = ev.target.closest ? ev.target.closest(".node") : null;
  if (!g) return;
  for (var i = 0; i < NODES.length; i++){
    if (nodeEl[NODES[i].key] && nodeEl[NODES[i].key].g === g){
      if (NODES[i].kind !== "core") dragging = NODES[i];
      break;
    }
  }
});

/* Python → JS 的三个入口（bridge._push 用 runJavaScript 调）。数据流不经过
   QWebChannel —— 那条路只回传事件（node_selected），把时序耦合压到最小。 */
function bridgeGraphicFull(s){ applyFull(JSON.parse(s)); }
function applyGraphicDelta(s){ applyDelta(JSON.parse(s)); }
function setRunningState(s){ running = (s === "true"); }
/* v2 聚焦语义: 三档 → 画布透明度/虚化(body.focus-*) */
function setFocusState(s){
  document.body.classList.remove("focus-map", "focus-even", "focus-chat");
  document.body.classList.add("focus-" + (s === "chat" ? "chat" : s === "map" ? "map" : "even"));
}

/* 守卫必须带上 qt：setWebChannel 没先于页面加载时（测试页/迟挂通道）
   qt 不存在，裸抛 ReferenceError 会杀掉同一脚本块里后面的 rAF 启动。 */
if (typeof QWebChannel !== "undefined" && typeof qt !== "undefined"){
  new QWebChannel(qt.webChannelTransport, function(ch){
    bridge = ch.objects.bridge;   /* 只为 node_selected 回传 */
  });
}
requestAnimationFrame(loop);
</script></body></html>
"""


def _page_html() -> str:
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

    def python_focus(self, mode: str):
        """v2 聚焦语义（三档 → 画布透明度/虚化）。走同一 _push 积压闸:
        页面未加载时存起来, loadFinished 一并补推。"""
        if self._run_js is not None:
            self._push("setFocusState", mode)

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

    def __init__(self, db_path=None, persona: str | None = None,
                 parent=None, enable_view: bool | None = None,
                 all_personas: list[str] | None = None):
        super().__init__(parent)
        self._db_path = db_path if db_path is not None else _default_db_path()
        self._persona = persona
        self._all_personas = all_personas
        self._bridge = _Bridge(self)
        self._bridge.node_selected.connect(self.node_selected)
        self._current_keys: set[str] = set()
        self._current_pos: dict = {}
        self._placeholder = None
        self._view = None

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
        page.setHtml(_page_html(), QUrl.fromLocalFile(str(font_dir()) + "/"))
        self._view = view
        self.layout().addWidget(view)

    def _on_load_finished(self, ok: bool):
        if not ok or self._view is None:
            return
        self._bridge._run_js = lambda code: self._view.page().runJavaScript(code)
        self._bridge.flush_pending()

    def has_view(self) -> bool:
        return self._view is not None

    def ensure_view(self):
        """占位 → 真视图的升级口（main_window 在需要时调）。"""
        self._ensure_view()

    # ── 数据 ──

    def set_persona(self, name: str):
        """整图切换（定调 3）：换人设 = 换一整张图，不留上一张的任何东西。"""
        self._persona = name
        self._current_keys = set()
        self._current_pos = {}
        self._bridge._pending_full = None
        self._bridge._pending_delta = None
        self.refresh()

    def refresh(self):
        """从库全量重推（含布局）。打开/切角色/手动刷走这条路。

        **先筛再布局**：只把要画的节点交给布局算法。拿 127 个算完再筛到 48，
        空出来的位置不会重新分配，画面会中间挤、四周空。
        """
        data = self._load_graph()
        if data is None:
            return
        keep = pick_nodes(data)
        view = subset_graph(data, keep)
        positions = kg.layout(view, self._canvas_w(), self._canvas_h())
        self._current_keys = {n.key for n in data.nodes}
        self._current_pos = positions
        self._bridge.python_load(self._payload(data, positions))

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

    def set_focus(self, mode: str):
        """v2 聚焦语义（星图主/均衡/聊天主 → 画布透明度/虚化）。"""
        if mode not in ("map", "even", "chat"):
            mode = "even"
        self._bridge.python_focus(mode)

    # ── 内部 ──

    def _canvas_w(self) -> float:
        return float(max(400, self.width()))

    def _canvas_h(self) -> float:
        return float(max(360, self.height()))

    def _load_graph(self) -> kg.GraphData | None:
        try:
            if self._persona:
                return kg.build_graph(self._db_path, [self._persona],
                                      all_personas=self._all_personas)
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
