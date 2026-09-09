"""PyInstaller runtime hook — 在 import 阶段前设置环境 + 加入 site-packages"""

# === 必须在任何 import 之前设置，防止 libiomp5md 多副本冲突导致 segfault ===
import os as _os_early
_os_early.environ.setdefault('KMP_DUPLICATE_LIB_OK', 'TRUE')

import sys
import os
import site


def _add_system_site_packages():
    """找到系统 Python 的 site-packages 并加入搜索路径"""
    # 方法1: site 模块
    try:
        for d in site.getsitepackages():
            if os.path.isdir(d) and d not in sys.path:
                sys.path.insert(0, d)
    except Exception:
        pass

    # 方法2: 直接从当前 Python 可执行文件推导
    try:
        import sysconfig
        sp = sysconfig.get_paths().get("purelib", "")
        if sp and os.path.isdir(sp) and sp not in sys.path:
            sys.path.insert(0, sp)
        sp2 = sysconfig.get_paths().get("platlib", "")
        if sp2 and os.path.isdir(sp2) and sp2 not in sys.path:
            sys.path.insert(0, sp2)
    except Exception:
        pass

    # 方法3 被移除：打包后用 sys.executable 调 subprocess 会递归自复制 EXE


_add_system_site_packages()
