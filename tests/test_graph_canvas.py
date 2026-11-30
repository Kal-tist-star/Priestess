"""记忆星图画布（`src/gui/graph_canvas.py`）+ 三档主角切换的门禁。

两个职责：
① 数据桥的**纯函数**与**积压-补推时序** —— payload 形状、增量锚位、
   "页面没好先积压、loadFinished 补推"（时序不可假设，关在桥里）；
② 定调 11 的**数值即规格** —— 档位 = 对话舱宽度 352/560/830 + 落盘键。

不测 JS 引擎的绘制细节（移植自 d-v3.html，规格出处在那边）；
真视图不建（offscreen 下 Chromium 太重），桥与载荷逻辑全部脱离视图单测。
"""

import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# ── 造库（列名对齐 knowledge_graph.load_memories，同 test_graph_panel）────

def _make_db(path, rows):
    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.execute(
        """CREATE TABLE memories (
            id INTEGER PRIMARY KEY, persona_id TEXT, user_msg TEXT, ai_msg TEXT,
            category TEXT, emotion TEXT, significance REAL, timestamp TEXT,
            used_count INTEGER, recall_count INTEGER, entity_tags TEXT)"""
    )
    conn.executemany(
        "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def _tag(**kw):
    return json.dumps(kw, ensure_ascii=False)


def _rows():
    return [
        (1, "银狼", "银狼今天又在改权限", "她一直那样", "fact", "平静",
         0.9, "2026-10-28T10:00", 3, 1, _tag(概念=["权限"])),
        (2, "银狼", "今晚要不要打游戏", "来", "life", "期待",
         0.8, "2026-10-28T22:00", 1, 0, _tag(概念=["游戏"])),
    ]


def test_memory_workbench_search_selection_and_scope_without_webengine(qapp, tmp_path):
    from src.gui.memory_workbench import MemoryWorkbench
    from src.services.knowledge_graph import memory_key
    from src.services.storage_service import StorageService

    path = tmp_path / "workbench.db"
    storage = StorageService(path)
    for contact, detail in (("qq:group:1", "群一的灯塔笔记"), ("qq:group:2", "群二的灯塔笔记")):
        storage.save_memory("银狼", "灯塔项目", detail, ["灯塔"], [], category="项目",
                            owner_id=contact, visibility="private")
    storage.save_memory("大肥鱼", "美食约定", "明天一起吃鱼", ["美食"], [], category="日常")
    page = MemoryWorkbench(db_path=path, persona="银狼", all_personas=["银狼", "大肥鱼"], enable_view=False)
    page.sync_scope("银狼", "qq:group:1")
    assert list(page._tree_items) == [memory_key(1)]

    page._search.setText("灯塔")
    page._search.returnPressed.emit()
    assert "群一的灯塔笔记" in page._detail.toPlainText()
    assert page.canvas._focused_key == memory_key(1)

    page._search.setText("没这条记忆")
    assert page._state.text() == "没有匹配的记忆"
    page.canvas._on_node_selected(memory_key(1))
    assert not page._search.text()
    assert page._tree.currentItem() is page._tree_items[memory_key(1)]

    page.sync_scope("银狼", "qq:group:2")
    assert list(page._tree_items) == [memory_key(2)]
    assert not page._detail.toPlainText()
    page.sync_scope("大肥鱼")
    assert list(page._tree_items) == [memory_key(3)]
    page.sync_scope("大肥鱼", "qq:group:3")
    assert page._state.text() == "这个范围还没有记忆"
    page.close()


def test_directory_can_locate_memory_outside_initial_map(qapp, tmp_path):
    from datetime import datetime
    from src.gui.graph_canvas import GraphCanvas, MAX_CANVAS_NODES
    from src.services.knowledge_graph import KIND_CORE, memory_key

    path = tmp_path / "many.db"
    stamp = datetime.now().isoformat(timespec="minutes")
    _make_db(path, [(i, "银狼", f"记录 {i}", "收到", "日常", "平静", 0.6, stamp, 0, 0, "{}")
                    for i in range(1, MAX_CANVAS_NODES + 5)])
    canvas = GraphCanvas(path, "银狼", enable_view=False, page_mode=True)
    canvas.refresh()
    outside = next(key for key in (memory_key(i) for i in range(1, MAX_CANVAS_NODES + 5))
                   if key not in canvas._rendered_keys)
    canvas.focus_node(outside)
    nodes = json.loads(canvas._bridge._pending_full)["nodes"]
    assert len(nodes) == MAX_CANVAS_NODES
    assert any(node["kind"] == KIND_CORE for node in nodes)
    assert any(node["key"] == outside for node in nodes)
    canvas.close()


# ── ① payload（纯函数） ─────────────────────────────────────────────────

def test_payload_carries_nodes_edges_and_stats():
    from src.services import knowledge_graph as kg
    from src.gui.graph_canvas import payload_from_graph

    data = kg.GraphData(
        nodes=[
            kg.GraphNode(key=kg.core_key("银狼"), kind=kg.KIND_CORE,
                         label="银狼", weight=1.0, persona="银狼"),
            kg.GraphNode(key=kg.memory_key(1), kind=kg.KIND_MEMORY,
                         label="改权限", weight=0.5, persona="银狼", used=3),
        ],
        edges=[kg.GraphEdge(a=kg.core_key("银狼"), b=kg.memory_key(1),
                            weight=2, kind=kg.EDGE_CROSS)],
        personas=["银狼"],
        stats={"memories": 1, "cross_edges": 1},
    )
    pos = {kg.core_key("银狼"): (100.0, 100.0), kg.memory_key(1): (150.0, 140.0)}
    p = payload_from_graph(data, pos, accent="#6f7bff", bg="#0e1014",
                           persona="银狼", fresh_keys=[kg.memory_key(1)])
    assert p["persona"] == "银狼" and p["accent"] == "#6f7bff"
    assert len(p["nodes"]) == 2
    core = next(n for n in p["nodes"] if n["kind"] == "core")
    assert core["r"] == 24.0, "核心球半径在 Python 侧定死（视觉规格不自动化）"
    mem = next(n for n in p["nodes"] if n["kind"] == "memory")
    assert mem["fresh"] is True and mem["used"] is True
    assert p["edges"][0]["cross"] is True, "EDGE_CROSS 必须标成 cross（跨人设边）"
    assert p["stats"]["memories"] == 1


def test_payload_drops_nodes_without_positions():
    """没拿到布局位的节点不进 payload —— 半个布局不能画半个谎。"""
    from src.services import knowledge_graph as kg
    from src.gui.graph_canvas import payload_from_graph

    data = kg.GraphData(
        nodes=[
            kg.GraphNode(key="a", kind=kg.KIND_CORE, label="A", weight=1.0,
                         persona="A"),
            kg.GraphNode(key="b", kind=kg.KIND_MEMORY, label="B", weight=0.5,
                         persona="A"),
        ],
        edges=[kg.GraphEdge(a="a", b="b", weight=1, kind="cooc")],
    )
    p = payload_from_graph(data, {"a": (1.0, 2.0)}, accent="#fff", bg="#000",
                           persona="A")
    assert [n["key"] for n in p["nodes"]] == ["a"]
    assert p["edges"] == [], "端点没位的边不许漏出去"


# ── ② 增量锚位（纯函数，定调 2：不重算全图） ────────────────────────────

def test_diff_positions_anchors_new_nodes_and_keeps_old():
    from src.services import knowledge_graph as kg
    from src.gui.graph_canvas import diff_positions

    core = kg.core_key("银狼")
    old_mem = kg.memory_key(1)
    new_mem = kg.memory_key(2)
    data = kg.GraphData(
        nodes=[
            kg.GraphNode(key=core, kind=kg.KIND_CORE, label="银狼", weight=1.0,
                         persona="银狼"),
            kg.GraphNode(key=new_mem, kind=kg.KIND_MEMORY, label="新记忆",
                         weight=0.5, persona="银狼"),
        ],
        edges=[kg.GraphEdge(a=core, b=new_mem, weight=1, kind="cooc")],
    )
    full = {core: (100.0, 100.0), old_mem: (160.0, 120.0), new_mem: (0.0, 0.0)}
    new_pos, fresh = diff_positions({core: (100.0, 100.0),
                                     old_mem: (160.0, 120.0)}, data, full)
    assert fresh == [new_mem]
    # 老节点纹丝不动；新节点贴着活邻居外推（≤47px）
    assert new_pos[new_mem] != full[new_mem]
    dx = new_pos[new_mem][0] - 100.0
    dy = new_pos[new_mem][1] - 100.0
    assert (dx * dx + dy * dy) <= 47.0 ** 2
    again = diff_positions({core: (100.0, 100.0), old_mem: (160.0, 120.0),
                            new_mem: (1.0, 1.0)}, data, full)
    assert again == ({}, []), "没有新节点就别产增量"


def test_diff_positions_is_reproducible():
    """外推方向用 crc32 不用内置 hash() —— 后者进程间随机化，"可复现"是谎。"""
    from src.services import knowledge_graph as kg
    from src.gui.graph_canvas import diff_positions

    data = kg.GraphData(
        nodes=[kg.GraphNode(key="m9", kind=kg.KIND_MEMORY, label="x",
                            weight=0.5, persona="A")],
        edges=[],
    )
    p1, _ = diff_positions({"core|A": (50.0, 50.0)}, data, {"m9": (0, 0)})
    p2, _ = diff_positions({"core|A": (50.0, 50.0)}, data, {"m9": (0, 0)})
    assert p1 == p2


# ── ③ 桥的积压-补推时序 ─────────────────────────────────────────────────

def test_canvas_buffers_until_page_ready(qapp, tmp_path):
    """页面没好 ⇒ payload 积压在桥里；flush 后补推且积压清空。"""
    from src.gui.graph_canvas import GraphCanvas

    db = tmp_path / "chats.db"
    _make_db(db, _rows())
    canvas = GraphCanvas(db_path=db, persona="银狼", enable_view=False)
    try:
        assert not canvas.has_view(), "offscreen 不许建真视图"
        canvas.refresh()
        buffered = canvas._bridge._pending_full
        assert buffered, "视图没建也要把图备好（生产上页面晚于首次取数）"
        payload = json.loads(buffered)
        assert payload["persona"] == "银狼"
        assert any(n["kind"] == "core" for n in payload["nodes"])

        canvas._bridge.flush_pending()
        assert canvas._bridge._pending_full is None, "补推之后不许再攒着"
    finally:
        canvas.deleteLater()


def test_grow_pushes_only_the_delta(qapp, tmp_path):
    """库长出新记忆 → 增量只含新节点与其边；没新东西就不推。"""
    from src.gui.graph_canvas import GraphCanvas
    import sqlite3

    db = tmp_path / "chats.db"
    _make_db(db, _rows())
    canvas = GraphCanvas(db_path=db, persona="银狼", enable_view=False)
    try:
        canvas.refresh()
        canvas._bridge._pending_full = None
        canvas._bridge._pending_delta = None

        canvas.grow()
        assert canvas._bridge._pending_delta is None, "没有新节点不许产增量"

        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (3, "银狼", "新长出来的记忆", "嗯", "fact", "平静",
             0.7, "2026-10-31T00:00", 0, 0, _tag(概念=["新东西"])))
        conn.commit()
        conn.close()

        canvas.grow()
        delta = canvas._bridge._pending_delta
        assert delta, "库长出了新记忆, 增量却没推"
        d = json.loads(delta)
        # 一条新记忆长出两个节点：记忆本身 + 新实体"新东西"（extract 的正常产物）
        assert len(d["nodes"]) == 2, f"增量节点数不对: {[n['key'] for n in d['nodes']]}"
        assert all(n["fresh"] for n in d["nodes"]), \
            "增量节点必须带 fresh（呼吸环是'刚刚长出'的标记，定调 2）"
        assert canvas._bridge._pending_full is None, "生长不许退化成整图重推"
    finally:
        canvas.deleteLater()


def test_set_persona_swaps_the_whole_map(qapp, tmp_path):
    """整图切换（定调 3）：换角色 = payload 的 persona/节点全换，旧图不留。"""
    from src.gui.graph_canvas import GraphCanvas

    db = tmp_path / "chats.db"
    _make_db(db, _rows() + [
        (9, "凯尔希", "凯尔希的记忆", "嗯", "fact", "平静",
         0.8, "2026-10-29T10:00", 0, 0, _tag(概念=["医疗"]))])
    canvas = GraphCanvas(db_path=db, persona="银狼", enable_view=False)
    try:
        canvas.set_persona("凯尔希")
        payload = json.loads(canvas._bridge._pending_full)
        assert payload["persona"] == "凯尔希"
        assert all("银狼" not in n["key"] for n in payload["nodes"]), \
            "换角色后上一张图的节点不许残留"
    finally:
        canvas.deleteLater()


def test_running_toggle_is_safe_without_view(qapp, tmp_path):
    """后台全停（定调 11 ③）在无视图/页面未就绪时绝不炸。"""
    from src.gui.graph_canvas import GraphCanvas

    db = tmp_path / "chats.db"
    _make_db(db, _rows())
    canvas = GraphCanvas(db_path=db, persona="银狼", enable_view=False)
    try:
        canvas.set_running(False)
        canvas.set_running(True)
    finally:
        canvas.deleteLater()


# ── ⑤ 画布取景：连通、分层、记忆不写字 ────────────────────────────────

def test_picked_nodes_stay_connected():
    """取顶必须按连通性取，不能按权重砍。

    纯按权重取前 N 个会挑出互不相连的记忆：链 A-B-C 里只选中 A 和 C，
    B 被砍掉，两个端点当场变孤岛，画面上是一地散点。这条钉死"从核心
    出发 BFS"的做法 —— 除了兜底补位的孤立点，每个节点都要能走到核心。
    """
    from src.services import knowledge_graph as kg
    from src.gui.graph_canvas import pick_nodes

    core = kg.core_key("银狼")
    # 一条 6 节的链，权重递减；链尾权重故意比链头的旁支高，
    # 纯权重截顶会跳过中间直接抓两头。
    nodes = [kg.GraphNode(key=core, kind=kg.KIND_CORE, label="银狼",
                          weight=1.0, persona="银狼")]
    edges = []
    for i in range(6):
        nodes.append(kg.GraphNode(key="m%d" % i, kind=kg.KIND_MEMORY,
                                  label="m%d" % i, weight=0.9 - 0.1 * i,
                                  persona="银狼"))
        edges.append(kg.GraphEdge(a=(core if i == 0 else "m%d" % (i - 1)),
                                  b="m%d" % i, weight=2, kind=kg.EDGE_TEMPORAL))
    data = kg.GraphData(nodes=nodes, edges=edges, personas=["银狼"])

    keep = pick_nodes(data, max_nodes=4)
    assert core in keep and len(keep) == 4
    # keep 里的每个点都要能从核心走到
    adj = {}
    for e in edges:
        adj.setdefault(e.a, []).append(e.b)
        adj.setdefault(e.b, []).append(e.a)
    seen, stack = {core}, [core]
    while stack:
        for nb in adj.get(stack.pop(), ()):
            if nb in keep and nb not in seen:
                seen.add(nb)
                stack.append(nb)
    assert seen == keep, "取出来的子图必须连通，否则链会被砍成孤点"


def test_memory_nodes_are_dots_and_have_no_label():
    """记忆是点，不是字。

    真库里 118 个记忆节点、label 平均 8.2 字最长 40 字，全画上去必然糊成
    一坨 —— 所以记忆不写字（悬停看卡片），而且半径必须明显小于实体。
    """
    from src.services import knowledge_graph as kg
    from src.gui.graph_canvas import payload_from_graph, radius_for

    data = kg.GraphData(
        nodes=[
            kg.GraphNode(key="c", kind=kg.KIND_CORE, label="银狼", weight=1.0,
                         persona="银狼"),
            kg.GraphNode(key="e", kind=kg.KIND_ENTITY, label="凯尔希",
                         weight=1.0, persona="银狼"),
            kg.GraphNode(key="m", kind=kg.KIND_MEMORY, label="一句话记忆",
                         weight=1.0, persona="银狼"),
        ],
        edges=[kg.GraphEdge(a="c", b="m", weight=1, kind=kg.EDGE_COOC),
               kg.GraphEdge(a="c", b="e", weight=1, kind=kg.EDGE_COOC)],
        personas=["银狼"],
    )
    pos = {"c": (100.0, 100.0), "e": (160.0, 100.0), "m": (160.0, 160.0)}
    p = payload_from_graph(data, pos, accent="#6f7bff", bg="#0e1014",
                           persona="银狼")
    by = {n["key"]: n for n in p["nodes"]}
    assert by["m"]["showLabel"] is False, "记忆节点不写字"
    assert by["e"]["showLabel"] is True and by["c"]["showLabel"] is True
    assert by["m"]["r"] < by["e"]["r"] < by["c"]["r"], "半径必须分层"
    # 同权重下记忆的半径上限也要压得住
    assert radius_for(kg.KIND_MEMORY, 1.0) <= 7.0
    assert radius_for(kg.KIND_CORE, 1.0) == 24.0


# ── ⑥ 定调 11 的数值即规格 + 落盘键（红线 10） ──────────────────────────

def test_graph_mode_constants_match_the_spec():
    """档位 = 对话柱**高度** 320/450/620（v5「星海」：柱从右侧竖条改成底部浮层，
    三档动的是高度不是宽度；宽度由窗宽统一算）。

    批 N6 补记: 星图另有独立页(starmap_window), 但主窗氛围底与三档切换器
    **保留**——独立页是"专门看图"的入口, 不取代氛围底。"""
    from src.gui.main_window import MainWindow
    assert MainWindow.GRAPH_MODES == ("map", "even", "chat")
    assert MainWindow.GRAPH_MODE_CABIN_H == {"map": 320, "even": 450, "chat": 620}
    assert set(MainWindow.GRAPH_MODE_LABELS) == {"map", "even", "chat"}
    # v3「台面」: 三档高度与 0.4s 缓动**一起退场** —— 对话柱不再是浮层，
    # 星图退成独立页(starmap_window)。档位配置项保留只是为了老配置读得回来。
    # 这里反过来钉"不许复活"：有人把动画常量加回来 = 旧设计回流，先过用户。
    import src.gui.graph_cabin as _gc
    for gone in ("GRAPH_CABIN_ANIM_MS", "GRAPH_MODE_CABIN_H"):
        assert not hasattr(_gc, gone), f"v3 不该再有 {gone}（三档动画已退场）"


def test_graph_mode_persists_across_config_roundtrip(tmp_path):
    """改 → 存 → 重读 → 还在（红线 10 的数据面）。"""
    from src.models.config import ConfigManager

    cfg_path = tmp_path / "settings.json"
    cm = ConfigManager(str(cfg_path))
    assert cm.get("ui.graph_mode", "even") == "even", "缺省档是均衡"
    cm.set("ui.graph_mode", "map")
    cm2 = ConfigManager(str(cfg_path))       # 模拟重启：新实例读同一个文件
    assert cm2.get("ui.graph_mode", "even") == "map"
