"""人设级 JSON 状态的跨实例同步（mixin）。

为什么需要
----------
桌面端和 QQ 侧各持一个 `ChatManager`，于是每个人设级服务（心情、生活、认知、
节奏、话题、评分……）都有两份内存副本。谁最后落盘谁覆盖，另一边永远看不到。

在 B 路线第一批/第二批里我们已经分别在 `MoodEngine` / `LifeSimulator` /
`CoreMemoryBlocks` 上手写过同一段逻辑（比 `st_mtime_ns`、变了就 `_load()`）。
这里把它抽出来，剩下九个服务直接混入，避免九份复制粘贴各自漂移。

用法
----
    class Foo(SyncedJsonState):
        def __init__(self, persona: str):
            ...
            self._load()
            self._note_signature()      # ① 构造后记一次基线

        def some_public_api(self):
            self._refresh()             # ② 每个入参用到内部状态的公开方法开头
            ...

        def _save(self):
            save_json_atomic(self._path, data)
            self._note_signature()      # ③ 自己写完也要更新基线

落点路径默认读 `self._path`；`PersonalityCore` / `ProactiveSystem` 用的是
`self._persistence_path`，改类属性 `_sync_path_attr` 即可。

一条容易写错的规矩：**写之前也要 `_refresh()`**。这些服务的状态几乎都是
"读旧 + 追加 + 整份覆盖"，只做读前同步的话，读的地方看着对，写入方却拿着
旧快照整份盖上去 —— 对方刚写的内容不是看不到，是被抹掉了。
"""

from typing import Optional

__all__ = ["SyncedJsonState"]


class SyncedJsonState:
    """按文件 mtime 判断"别人写过没有"，变了就重读。

    子类必须提供 `_load()`；本类不负责解析文件内容，只负责决定何时重读。
    """

    _sync_path_attr = "_path"

    def _sync_path(self):
        return getattr(self, self._sync_path_attr, None)

    def _note_signature(self) -> None:
        """记录当前文件的指纹，作为"我看到的版本"。"""
        path = self._sync_path()
        if path is None:
            self._file_sig = None
            return
        try:
            self._file_sig = path.stat().st_mtime_ns
        except OSError:
            self._file_sig = None

    def _refresh(self) -> None:
        """若磁盘上更新过，采纳别人的写入（last-writer-wins）。

        路径缺失（`__new__` 造的半对象 / 纯逻辑单测）时直接返回 —— 这类对象
        没有落点，也就没有"别人的写入"要采纳。
        """
        path = self._sync_path()
        if path is None:
            return
        try:
            sig: Optional[int] = path.stat().st_mtime_ns
        except OSError:
            return
        if sig != getattr(self, "_file_sig", None):
            self._load()
            self._file_sig = sig
