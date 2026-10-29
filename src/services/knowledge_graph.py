"""知识图谱数据层 —— 只读仪表，不写任何东西。

设计来源：`docs/superpowers/specs/2026-10-27-knowledge-graph-panel-backlog.md`。
它验收的是批次 5（银狼 + 大肥鱼关系从零生长）——节点长出来了 = 关系真的在生长。

三条硬约束，写在最前面（改这个文件前先读）：

1. **只读**。本模块只 SELECT，不 CREATE / INSERT / UPDATE；打开库优先走
   `mode=ro` URI —— 面板和 GUI 主进程共用 `chats.db`（WAL），拿写连接会抢锁，
   而它本来也不需要写。
2. **不做消歧、不做推理**。实体就是 `entity_tags` 里的原文，重复就重复，
   拼写不同就是两个节点。超过 `MAX_ENTITY_LEN` 的"实体"直接丢弃 —— 实测库里
   存在 `{"爱好": ["到一手很妙的重构"]}` 这种把整句塞进实体槽的情况，
   照画会把图糊成一团，而且那不是实体。
3. **GUI 无关**。Qt 只在 `graph_panel.py` 出现；本模块可以在无显示环境下测。

`entity_tags` 的真实格式（`storage_service.py:155` 建的列，写入侧在
`memory_consolidator.py`）：

    {"爱好": ["到一手很妙的重构"], "人名": ["银狼"]}   # 类别 -> 实体列表

坏格式一律容忍：非 JSON、JSON 但不是 dict、value 是 str 而不是 list、
空列表 —— 全部当"这条记忆没有实体"，绝不让一条脏数据炸掉整张图。
"""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

# 超过这个长度的"实体"不是实体，是一句话（实测库里确有整句塞进实体槽的）。
MAX_ENTITY_LEN = 24
# 一条记忆最多采信这么多个实体；抽取出错时也不会让单个节点把图连成蜘蛛网。
MAX_ENTITIES_PER_MEMORY = 12
# 图上最多画这么多条记忆节点（按 significance 降序取）。库再大也不糊。
MAX_MEMORY_NODES = 400

KIND_CORE = "core"
KIND_ENTITY = "entity"
KIND_MEMORY = "memory"

EDGE_COOC = "cooc"
EDGE_CROSS = "cross"


@dataclass(frozen=True)
class GraphNode:
    """一个节点。

    `weight` 是 0..1 的显示权重（半径/亮度），**不是**业务意义 —— 它只在
    同一张图内部可比，跨图不可比（图会随库增长而重标定）。
    """

    key: str
    kind: str
    label: str
    weight: float
    persona: str
    ref_id: int | None = None
    detail: str = ""
    used: int = 0
    significance: float = 0.0


@dataclass(frozen=True)
class GraphEdge:
    a: str
    b: str
    weight: int
    kind: str


@dataclass
class GraphData:
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    personas: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def node(self, key: str) -> GraphNode | None:
        for n in self.nodes:
            if n.key == key:
                return n
        return None

    def neighbors(self, key: str) -> list[GraphNode]:
        """和 key 直接相连的节点（按边权降序）。"""
        seen: dict[str, int] = {}
        for e in self.edges:
            other = e.b if e.a == key else (e.a if e.b == key else None)
            if other is None:
                continue
            seen[other] = max(seen.get(other, 0), e.weight)
        out = [self.node(k) for k in seen]
        return sorted([n for n in out if n], key=lambda n: -seen[n.key])


# ---------------------------------------------------------------- 解析


def parse_entity_tags(raw: object) -> dict[str, list[str]]:
    """把 entity_tags 列解析成 {类别: [实体名]}，坏数据返回空 dict。

    容忍的坏形态（都是实测/历史数据里可能出现的）：None、''、'[]'、
    'null'、非 JSON、{"a": "单个字符串"}、{"a": [123]}。
    """
    if not raw:
        return {}
    if isinstance(raw, dict):
        data = raw
    else:
        text = str(raw).strip()
        if not text or text in ("{}", "[]", "null", "None"):
            return {}
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return {}
    if not isinstance(data, dict):
        return {}

    out: dict[str, list[str]] = {}
    for category, values in data.items():
        if not isinstance(category, str):
            continue
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, (list, tuple)):
            continue
        cleaned: list[str] = []
        for v in values:
            if not isinstance(v, str):
                continue
            name = _norm_entity(v)
            if name and name not in cleaned:
                cleaned.append(name)
        if cleaned:
            out[category] = cleaned[:MAX_ENTITIES_PER_MEMORY]
    return out


def _norm_entity(text: str) -> str:
    """实体名清洗：去首尾空白、折叠内部空白。

    不做同义合并（那是消歧，明确不做）；只保证同一个名字不会被空格拆成两个节点。
    """
    name = " ".join(str(text).split())
    if not name or len(name) > MAX_ENTITY_LEN:
        return ""
    return name


def entity_key(name: str) -> str:
    return f"ent:{name}"


def memory_key(memory_id: int) -> str:
    return f"mem:{memory_id}"


def core_key(persona: str) -> str:
    return f"core:{persona}"


# ---------------------------------------------------------------- 读库


def _open_readonly(db_path: str | Path) -> sqlite3.Connection:
    """只读打开。

    先试 `mode=ro`：面板和 GUI 共用 WAL 库，只读句柄不会抢写锁、也不会在
    库目录不可写时因为要建 `-wal`/`-shm` 而失败（本机 `D:\\普瑞塞斯` 对
    低完整性进程不可写，这是实测踩过的坑）。

    **再退 `mode=ro&immutable=1`**：库目录整个只读、连 `-shm` 都建不出来时，
    普通 ro 会报 `unable to open database file`（实测：沙箱里低完整性进程读
    `data/chats.db`）。immutable 声明"没有别人在写"，绕开 WAL 伴生文件；
    代价是可能看不到尚未 checkpoint 的最新几笔写入——对一张观测星图无所谓，
    拿到旧一点的数据也比整片空白强。

    极端情况（老库没有 WAL、URI 不被支持）退回普通连接 —— 那时它本来就写不动。
    """
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"记忆库不存在: {path}")
    base = f"file:{quote(path.as_posix())}"
    for suffix in ("?mode=ro", "?mode=ro&immutable=1"):
        try:
            conn = sqlite3.connect(base + suffix, uri=True)
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
            return conn
        except sqlite3.Error:
            continue
    return sqlite3.connect(str(path))


def load_memories(
    db_path: str | Path,
    personas: list[str] | None = None,
) -> list[dict]:
    """读出参与绘图的记忆行（已解析 entity_tags）。只读。"""
    conn = _open_readonly(db_path)
    try:
        conn.row_factory = sqlite3.Row
        sql = (
            "SELECT id, persona_id, user_msg, ai_msg, category, emotion, "
            "significance, timestamp, used_count, recall_count, entity_tags "
            "FROM memories"
        )
        params: list[object] = []
        if personas:
            sql += " WHERE persona_id IN (" + ",".join("?" * len(personas)) + ")"
            params.extend(personas)
        sql += " ORDER BY significance DESC, id DESC LIMIT ?"
        params.append(MAX_MEMORY_NODES)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    out: list[dict] = []
    for r in rows:
        try:
            sig = float(r["significance"] or 0.0)
        except (TypeError, ValueError):
            sig = 0.0
        out.append({
            "id": int(r["id"]),
            "persona": str(r["persona_id"] or ""),
            "user_msg": str(r["user_msg"] or ""),
            "ai_msg": str(r["ai_msg"] or ""),
            "category": str(r["category"] or ""),
            "emotion": str(r["emotion"] or ""),
            "significance": sig,
            "timestamp": str(r["timestamp"] or ""),
            "used": int(r["used_count"] or 0),
            "recall": int(r["recall_count"] or 0),
            "entities": parse_entity_tags(r["entity_tags"]),
        })
    return out


def known_personas(db_path: str | Path) -> list[str]:
    """库里有记忆的人设（按记忆条数降序）。"""
    conn = _open_readonly(db_path)
    try:
        rows = conn.execute(
            "SELECT persona_id, COUNT(*) AS n FROM memories "
            "GROUP BY persona_id ORDER BY n DESC"
        ).fetchall()
    finally:
        conn.close()
    return [str(r[0]) for r in rows if r[0]]


# ---------------------------------------------------------------- 组装


def build_graph(
    db_path: str | Path,
    personas: list[str] | None = None,
    *,
    all_personas: list[str] | None = None,
) -> GraphData:
    """组装节点与边。

    - personas: 要画的人设（None = 库里有记忆的全部人设）
    - all_personas: 用来识别"跨人设"的完整人设名单。默认等于 personas；
      传全量名单时，A 的记忆里提到没被选中的人设 B，边仍会被标成 cross
      （否则"两只鱼互聊"最关键的观测物会因为你只选了 A 而消失）。
    """
    memories = load_memories(db_path, personas)
    picked = personas or sorted({m["persona"] for m in memories})
    roster = list(dict.fromkeys(list(all_personas or []) + list(picked)))

    nodes: dict[str, GraphNode] = {}
    edges: dict[tuple[str, str, str], int] = {}

    # 实体出现次数与"支撑它的记忆"
    ent_count: dict[str, int] = {}
    ent_personas: dict[str, set[str]] = {}
    ent_detail: dict[str, list[str]] = {}

    for p in picked:
        nodes[core_key(p)] = GraphNode(
            key=core_key(p), kind=KIND_CORE, label=p, weight=1.0,
            persona=p, detail=f"人设核心 · {p}",
        )

    cross_pairs: set[tuple[str, str]] = set()

    for m in memories:
        persona = m["persona"]
        mkey = memory_key(m["id"])
        if mkey not in nodes:
            # 记忆节点权重：显著度为主，真被用上（used_count）加分 —— 用上才亮。
            sig = max(0.0, min(1.0, m["significance"]))
            used_boost = min(1.0, m["used"] / 5.0)
            nodes[mkey] = GraphNode(
                key=mkey, kind=KIND_MEMORY, label=m["user_msg"][:40],
                weight=0.35 + 0.65 * (0.6 * sig + 0.4 * used_boost),
                persona=persona, ref_id=m["id"],
                detail=_memory_detail(m), used=m["used"], significance=sig,
            )
        if persona in picked:
            _bump(edges, (core_key(persona), mkey, EDGE_COOC), 1)

        # 一条记忆内的实体两两共现 —— 这是边的主要来源。
        names: list[str] = []
        for vals in m["entities"].values():
            for name in vals:
                if name not in names:
                    names.append(name)
        names = names[:MAX_ENTITIES_PER_MEMORY]

        for name in names:
            ekey = entity_key(name)
            ent_count[name] = ent_count.get(name, 0) + 1
            ent_personas.setdefault(name, set()).add(persona)
            bucket = ent_detail.setdefault(name, [])
            if len(bucket) < 20:
                bucket.append(m["user_msg"][:60])
            if ekey not in nodes:
                nodes[ekey] = GraphNode(
                    key=ekey, kind=KIND_ENTITY, label=name, weight=0.5,
                    persona=persona, detail=f"实体 · {name}",
                )
            # 实体 ↔ 人设核心：这条属于"谁说起它"。实体名撞上别的人设名时，
            # 整条边升级成 cross（跨人设关系，批次 5 的验收物）。
            is_cross = name in roster and name != persona
            _bump(edges, (core_key(persona), ekey,
                          EDGE_CROSS if is_cross else EDGE_COOC), 1)
            if is_cross:
                cross_pairs.add((persona, name))
                if core_key(name) in nodes:
                    _bump(edges, (core_key(persona), core_key(name), EDGE_CROSS), 1)

        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                _bump(edges, (entity_key(names[i]), entity_key(names[j]), EDGE_COOC), 1)

    # 实体权重：按出现次数在对数尺度上归一 —— 线性归一会被单一高频实体压扁。
    top = max(ent_count.values()) if ent_count else 1
    for name, count in ent_count.items():
        ekey = entity_key(name)
        node = nodes.get(ekey)
        if node is None:
            continue
        ratio = math.log1p(count) / math.log1p(top)
        nodes[ekey] = GraphNode(
            key=node.key, kind=node.kind, label=node.label,
            weight=0.30 + 0.60 * ratio, persona=node.persona,
            detail=(f"实体 · {name} · 出现在 {count} 条记忆"
                    f"（{'/'.join(sorted(ent_personas[name]))}）"),
        )

    # 核心节点：被别的人设提到，说明它在别人的记忆里活着 —— 加权到 1.0 之外没意义，
    # 但要让它在图里显眼（它本来就是最该被看见的一颗球）。
    for p in picked:
        ck = core_key(p)
        node = nodes.get(ck)
        if node is None:
            continue
        n = ent_count.get(p, 0)
        detail = f"人设核心 · {p}"
        if n:
            detail += f" · 被别的记忆提到 {n} 次"
        nodes[ck] = GraphNode(
            key=ck, kind=node.kind, label=node.label, weight=1.0,
            persona=node.persona, detail=detail,
        )

    edge_list = [
        GraphEdge(a=a, b=b, weight=w, kind=k)
        for (a, b, k), w in edges.items()
        if a in nodes and b in nodes and a != b
    ]

    stats = {
        "memories": len(memories),
        "entities": len(ent_count),
        "cores": len(picked),
        "edges": len(edge_list),
        "cross_edges": sum(1 for e in edge_list if e.kind == EDGE_CROSS),
        "cross_personas": sorted({f"{a}→{b}" for a, b in cross_pairs}),
        "used_memories": sum(1 for m in memories if m["used"] > 0),
    }
    return GraphData(
        nodes=list(nodes.values()), edges=edge_list,
        personas=picked, stats=stats,
    )


def _bump(edges: dict[tuple[str, str, str], int], key: tuple[str, str, str], n: int) -> None:
    """无向边累加：端点排序后作为字典键，A→B 与 B→A 记同一条。"""
    a, b, kind = key
    norm = (a, b, kind) if a <= b else (b, a, kind)
    edges[norm] = edges.get(norm, 0) + n


def _memory_detail(m: dict) -> str:
    who = m["persona"]
    head = f"[{m['timestamp'][:16]}] {who} · 显著度 {m['significance']:.2f}"
    if m["used"]:
        head += f" · 真用上 {m['used']} 次"
    if m["recall"]:
        head += f" · 被想起 {m['recall']} 次"
    body = f"主人：{m['user_msg']}"
    if m["ai_msg"]:
        body += f"\n{who}：{m['ai_msg']}"
    return head + "\n" + body


# ---------------------------------------------------------------- 布局


def layout(
    data: GraphData,
    width: float,
    height: float,
    *,
    iterations: int = 140,
    seed: int = 20261029,
) -> dict[str, tuple[float, float]]:
    """力导向布局（Fruchterman-Reingold 简化版），返回 key -> (x, y)。

    刻意自己写而不是拉依赖：节点量级是几百，140 次迭代在毫秒级；引一个
    布局库会把"只读仪表"变成"多一个要打包的东西"。

    人设核心钉在同心圆上（一个核心居中，多个核心均匀分布）—— 参照图里
    "中央独立核心球"的那一条，也避免力导向把核心甩到边缘。
    """
    keys = [n.key for n in data.nodes]
    n = len(keys)
    if n == 0:
        return {}
    if n == 1:
        return {keys[0]: (width / 2, height / 2)}

    rng = _Rng(seed)
    area = width * height
    k = math.sqrt(area / n) * 0.75          # 理想边长
    cx, cy = width / 2, height / 2
    radius = min(width, height) * 0.32

    cores = [x.key for x in data.nodes if x.kind == KIND_CORE]
    pinned: dict[str, tuple[float, float]] = {}
    for i, ck in enumerate(cores):
        if len(cores) == 1:
            pinned[ck] = (cx, cy)
        else:
            ang = 2 * math.pi * i / len(cores) - math.pi / 2
            pinned[ck] = (cx + radius * 0.55 * math.cos(ang),
                          cy + radius * 0.55 * math.sin(ang))

    # 初始位置：环形 + 抖动（纯随机会让头几次迭代表现得像爆炸）
    pos: dict[str, list[float]] = {}
    for i, key in enumerate(keys):
        if key in pinned:
            pos[key] = [pinned[key][0], pinned[key][1]]
        else:
            ang = 2 * math.pi * i / n
            r = radius * (0.55 + 0.45 * rng.next())
            pos[key] = [cx + r * math.cos(ang), cy + r * math.sin(ang)]

    idx = {k2: i for i, k2 in enumerate(keys)}
    pairs = [(idx[e.a], idx[e.b], e.weight) for e in data.edges
             if e.a in idx and e.b in idx]
    weight_sum = [0.0] * n
    for a, b, w in pairs:
        weight_sum[a] += w
        weight_sum[b] += w
    max_ws = max(weight_sum) or 1.0

    temp = min(width, height) * 0.12
    cooling = temp / (iterations + 1)

    for _ in range(iterations):
        disp = [[0.0, 0.0] for _ in range(n)]
        # 斥力：全对，O(n²)。400 节点 = 8 万次/轮 × 140 轮 ≈ 1100 万次浮点，
        # 一次性算完存起来，不放在 paint 里。
        for i in range(n):
            xi, yi = pos[keys[i]]
            for j in range(i + 1, n):
                xj, yj = pos[keys[j]]
                dx = xi - xj
                dy = yi - yj
                d2 = dx * dx + dy * dy
                if d2 < 0.01:
                    d2 = 0.01
                    dx = rng.next() - 0.5
                    dy = rng.next() - 0.5
                d = math.sqrt(d2)
                force = (k * k) / d
                ux, uy = dx / d, dy / d
                disp[i][0] += ux * force
                disp[i][1] += uy * force
                disp[j][0] -= ux * force
                disp[j][1] -= uy * force
        # 引力：只沿边，按边权加权
        for a, b, w in pairs:
            xa, ya = pos[keys[a]]
            xb, yb = pos[keys[b]]
            dx, dy = xa - xb, ya - yb
            d = math.hypot(dx, dy) or 0.01
            force = (d * d) / k * (0.5 + 0.5 * w / max(1, max_ws))
            ux, uy = dx / d, dy / d
            disp[a][0] -= ux * force
            disp[a][1] -= uy * force
            disp[b][0] += ux * force
            disp[b][1] += uy * force
        # 向心力：防止孤立点漂到画布外
        for i, key in enumerate(keys):
            if key in pinned:
                pos[key] = list(pinned[key])
                continue
            xi, yi = pos[key]
            disp[i][0] += (cx - xi) * 0.02
            disp[i][1] += (cy - yi) * 0.02
            dx, dy = disp[i]
            d = math.hypot(dx, dy) or 0.01
            step = min(d, temp)
            pos[key][0] = xi + dx / d * step
            pos[key][1] = yi + dy / d * step
        temp = max(0.5, temp - cooling)

    # 缩放锚点 = **核心的质心**，不是 bbox 中心。区别实测过：核心球是钉住的，
    # 但力导向会把记忆点推远，bbox 中心随之漂移，于是"中央的核心球"被缩放到
    # 画布右侧 (368, 368)。以核心质心为锚，核心必在正中，外围点绕它铺开。
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, width * 0.25, 1.0)
    span_y = max(max_y - min_y, height * 0.25, 1.0)
    pad = 28.0
    scale = min((width - 2 * pad) / span_x, (height - 2 * pad) / span_y, 1.6)
    anchor_pts = list(pinned.values()) or [((min_x + max_x) / 2, (min_y + max_y) / 2)]
    acx = sum(p[0] for p in anchor_pts) / len(anchor_pts)
    acy = sum(p[1] for p in anchor_pts) / len(anchor_pts)
    out: dict[str, tuple[float, float]] = {}
    for key, (x, y) in pos.items():
        out[key] = (
            max(pad, min(width - pad, (x - acx) * scale + cx)),
            max(pad, min(height - pad, (y - acy) * scale + cy)),
        )
    return out


class _Rng:
    """确定性 LCG —— 布局要可复现，测试才能断言"同样的输入给同样的图"。"""

    def __init__(self, seed: int) -> None:
        self._s = seed & 0xFFFFFFFF

    def next(self) -> float:
        self._s = (1103515245 * self._s + 12345) & 0x7FFFFFFF
        return self._s / 0x7FFFFFFF
