import ast
import os
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

_SRC = os.path.join(_ROOT, "src")


# ══════════════════════════════════════════════════════════
#  测试期日志导到 tmp(登记项 12)
# ══════════════════════════════════════════════════════════
# 症状: 每跑一次全量, 用户的**真实** logs/puresis.log 就被追加几十行(实测 2026-09-12:
#   一次全量 20224 → 20318 行, +94;其中多数是 INFO(chat_manager 建会话), 也夹着
#   测试故意制造的 ERROR)。根因: src/utils/logger.py 的 _setup_root_logger() 把
#   RotatingFileHandler 指到 project_root()/logs, 而 pytest 会话**从收集期**起就已经
#   导入了 src 模块(模块级 get_logger → 建 handler)。测试沙箱管住了
#   settings.json / chats.db / memories, 唯独没管日志。
#
# 为什么抢在 conftest **导入期**动手(而不是只在 fixture 里换 handler):
#   conftest 早于任何 test_*.py 被导入, 此刻 handler 可能还没建 —— 抢先换掉
#   `_setup_root_logger` 就与"什么时候建"无关; 等 fixture 起来再换, 收集期一旦有
#   人 log 一行(今天没有, 明天可能), 那一行已经落进真实文件了。
#   实现上**不复制**原函数形状: 原样调它一次, 只把函数内 `from ..utils.path_utils
#   import project_root` 拿到的那个名字临时指向 tmp(所以"只有目录不同"), 调完立刻
#   还原 —— 真实 project_root 还得给 assets/ 那些用。
_TEST_LOG_DIR = Path(tempfile.mkdtemp(prefix="puresis_test_logs_"))

# 仅替换 ChatManager 的 SQLite 路径仍会把角色 JSON、审计和自动备份
# 写回应用目录。必须早于第一次导入 src，连同模块级缓存一起隔离。
os.environ["PURESIS_DATA_ROOT"] = str(_TEST_LOG_DIR)
os.environ["PURESIS_LOG_DIR"] = str(_TEST_LOG_DIR / "logs")


def _pin_log_dir_to_tmp(log_dir: Path) -> None:
    """把 app 日志文件 handler 的落点钉到 log_dir(只换目录, 不复制原函数的形状)"""
    import src.utils.logger as app_logger
    from src.utils import path_utils

    real_setup = app_logger._setup_root_logger

    def _setup_into(log_dir=log_dir, real_setup=real_setup):
        orig = path_utils.project_root
        path_utils.project_root = lambda: log_dir
        try:
            real_setup()
        finally:
            path_utils.project_root = orig      # 真实 project_root 还要给 assets/ 用

    app_logger._setup_root_logger = _setup_into


def _app_log_files() -> list:
    """puresis 日志器上所有文件 handler 的落点"""
    import logging
    from logging import FileHandler
    return [Path(h.baseFilename)
            for h in logging.getLogger("puresis").handlers
            if isinstance(h, FileHandler)]


_pin_log_dir_to_tmp(_TEST_LOG_DIR)


@pytest.fixture(scope="session", autouse=True)
def _puresis_logs_land_in_tmp():
    """门禁: 测试期的日志必须落在 tmp, 不许碰用户的 logs/puresis.log

    上面导入期那一步已经把落点钉好了, 这里只**核**: 哪天有人绕开 get_logger 自己
    建 handler、或把 _setup_root_logger 换回去, 这条就红 —— 而不是悄悄往用户文件里
    写(记录在案的那次实测: 每跑一次全量 +94 行)。

    `get_logger` 这一发是幂等的: 若整个会话到此刻还没人碰过 app 日志, 现在才建
    handler —— 落点同样在 tmp, 于是"没建过"不构成假红。

    日志留在 tmp 不删: 会话崩一次时那份 traceback 就在 `puresis_test_logs_*` 里,
    与用户真实日志互不污染(也方便出问题时就地看)。

    **作用域**(如实 —— 上一版 docstring 说得比代码宽): 本门禁只核
    `logging.getLogger("puresis")` 上的 `FileHandler`(那是 `setup_logger` 建的
    那一个)。别的路径(第三方库自建 handler / 直接 `open()` 写文件 / 别的 logger)
    不在覆盖内 —— 要覆盖得先让它也走 `get_logger`。

    **红的方式**: 走 `pytest.exit(..., returncode=1)` 只打**一份**读数, 与同文件
    上面那条字体悬挂检查一致 —— session 级 autouse fixture 用 `assert` 报红会被
    **每个用例各报一次**(实测 219 errors, 逐字相同, 信息量为零); 单条读数 + 退出码
    1 在 CI 上等价于红灯, 但看得见。
    """
    from src.utils.logger import get_logger
    from src.utils.path_utils import data_root
    if data_root().resolve() != (_TEST_LOG_DIR / "data").resolve():
        pytest.exit("测试数据目录未隔离，停止以保护聊天、记忆与备份", returncode=1)
    get_logger(__name__)
    stale = [p for p in _app_log_files() if _TEST_LOG_DIR not in p.parents]
    if not _app_log_files() or stale:
        pytest.exit(
            f"测试期日志没有落到 tmp({stale or '一个文件 handler 都没有'}) —— "
            f"落点应当是 {_TEST_LOG_DIR}。记录在案的那次实测: 每跑一次全量就往用户"
            f"真实的 logs/puresis.log 追加 94 行。", returncode=1)
    yield


# ══════════════════════════════════════════════════════════
#  工具审计 / 权限的测试沙箱（2026-10-27）
# ══════════════════════════════════════════════════════════
# 事故: `tests/` 里所有真调 `tools_spec.execute()` 的用例都会往用户真实的
# `data/tools/audit.jsonl` 追加一行（实测一次全量 17 行；台账里 321/324 是
# 测试垃圾，只有 3 行是银狼真实调用）。审计是"事后回答谁做了什么"的底账，
# 被测试噪声淹掉等于没有底账。
#
# 这一发同时压住三件事:
#   1. 审计目录钉到 tmp_path —— 用例再怎么调 execute() 也写不到用户文件；
#   2. `PURESIS_TOOLS=""` / `PURESIS_TOOL_ALLOW="none"` 显式占位 —— 权限
#      解析里"显式 env 优先"，于是开发机 settings.json 刚被授权开 computer
#      也不会串进测试（默认组 + 默认拒绝 destructive 与今天逐字节一致）；
#   3. 清 `_REGISTRY` 与 effective 权限 —— 防止某个用例 build 出全开注册表后
#      后面的用例捡到。
@pytest.fixture(autouse=True)
def _isolate_tool_runtime(tmp_path, monkeypatch):
    from src.tools import spec as tools_spec
    from src.services import skills as skills_service

    monkeypatch.delenv("PURESIS_AUDIT_DIR", raising=False)
    monkeypatch.delenv("PURESIS_SKILLS_ROOT", raising=False)
    skills_service.set_skills_root(tmp_path / "skills")
    tools_spec.set_audit_dir(tmp_path / "tools")
    monkeypatch.setenv("PURESIS_TOOLS", "")
    monkeypatch.setenv("PURESIS_TOOL_ALLOW", "none")
    monkeypatch.setattr(tools_spec, "_EFFECTIVE_GROUPS", None, raising=False)
    monkeypatch.setattr(tools_spec, "_EFFECTIVE_ALLOW", None, raising=False)
    monkeypatch.setattr(tools_spec, "_REGISTRY", None, raising=False)
    yield
    tools_spec.set_audit_dir(None)
    skills_service.set_skills_root(None)


# ══════════════════════════════════════════════════════════
#  主题/角色色归位(视觉用例的隐式全局状态)
# ══════════════════════════════════════════════════════════
# 症状(2026-11-02 v3 收口时踩到): `tests/test_smoke_glass.py` 里十几条
#   "标题栏/角色头/accent 跟随令牌"的像素断言, 单独跑全绿、**跟其他文件一起跑
#   就红**。根因是 `styles` 的 accent/mode 与旧 `Theme`(`_current`)都是模块级
#   单例, 而 `test_chat_theme_switch.py` 会真的切主题、`test_design_tokens.py`
#   会真的换角色色 —— 用例结束时没人归位, 下一条就在"上一任留下的浅色 + 流萤"
#   里构建窗口, 却拿深色期望去比。
#
# 为什么要 autouse 而不是挨个文件加: 任何**读全局视觉状态**的用例都受同一影响,
#   挨个补是补不完的(这一轮先红了 16 条, 明天新增一条又可能红)。
# 为什么放在用例前而不是后: 归位是"给每个用例一个干净的起点", 用例内部怎么
#   切都行; 只在收尾归位的话, 第一个用例仍然继承上一个文件留下的脏状态。
@pytest.fixture(autouse=True)
def _reset_persona_theme_state():
    from src.gui import styles
    from src.gui import design_tokens as dt

    styles.set_theme("night")                       # 旧 Theme 单例 → THEME_NIGHT
    styles.set_theme_mode(dt.DEFAULT_MODE)          # 令牌层 → 深色
    styles.set_persona_accent("silver_wolf")        # 角色色 → 默认
    yield


# ══════════════════════════════════════════════════════════
#  出口名悬挂检查(P3C-2d, 审查 I3)
# ══════════════════════════════════════════════════════════
# 为什么整条检查挂在 conftest 的 session 级 autouse 上, 而不是写进某个 test_*.py:
#   虚函数(paintEvent / sizeHint / 定时器回调等)里未捕获的异常**会让整个进程消失**,
#   不是失败一个用例 —— 实测把 chat_widgets 的 px_font 改成 px_fontx(悬挂名)后,
#   渲染类用例直接把解释器带走(0xC0000409, stderr 全空), 后面的门禁连报红的机会都
#   没有; 若悬挂的恰是 px 出口, 那些断言则**永远不会有红**。
#   所以这条检查必须: ①先于任何 Qt 用例执行(session 级 autouse fixture 在第一个
#   用例的其它 fixture 之前装配); ②不 import Qt(纯 AST, 毫秒级)。
#
#   ⚠️ **口径更正(P3C-9 终审实测)**: 旧说法"PyQt5 对虚函数异常一律 abort 进程"
#   把两件事混成了一件, 而它们的行为完全不同:
#     · **没装自定义 excepthook 的进程**(PyQt 默认钩子; 例如只把 `src.gui.*`
#       import 进来的最小复现) ⇒ Windows fatal exception, **exit 127、无 summary、
#       静默死**(radial_menu 那条 setWidth 的历史缺陷实测)。
#     · **装了钩子的进程** ⇒ 异常被**收到**、进程存活: main.py 的 crash.log 钩子里
#       162 条 `radial_menu.py ... in paintEvent` 的 traceback 与它的写入格式逐字
#       对应; src.utils.logger 装的钩子同理(它写 logs/puresis.log)。
#       ⇒ 所以"excepthook 够不着虚函数异常"是**错的**; 真正要记的是"**没装钩子的
#       进程没有人接得住它**"。
#     · pytest 会话里两条都不成立(会话从收集期起就装上了 app 的 logger 钩子) ——
#       但**不许依赖它**: 删掉钩子/换个进程就回到 exit 127, 而"先红"的价值正在于
#       让这类名字在**任何**宿主下都有人管。同理, 门禁本身不 import Qt。
#
#   📌 **新事实登记(P3C-9, 归 P4/P5)**: `crash.log` 现 2.3MB / 7893 条"未捕获的
#   异常"(其中 162 条是 radial_menu.paintEvent), **自 2026-06-03 起没有轮转、也
#   没有任何代码或脚本读它** —— 它是用户报障前最后一次运行的现场, 该给它一条
#   读取/轮转路径(或与 logs/ 的 RotatingFileHandler 合并)。
#
# 规则: 凡**被调用**且名字里含 "font" 的标识符, 必须能在同模块内找到绑定 ——
#   import / from-import(含别名) / def / class / 赋值 / 参数 / for 目标 /
#   推导式目标 / with-as / except-as / global 声明。
# 也就是说: 改名(px_font -> px_fontx)或漏 import 都会在这里**先红**, 且进程活着。
# 已知盲区(与结构门禁同源): ①属性形态(styles.px_fontx(...))看不到 —— 但那种
# 写法在运行时是 AttributeError(响亮), 不是静默; ②`from x import *` 的模块
# 无法静态判定, 直接跳过(当前 src/ 无此写法)。
_FONT_HINT = "font"


def _bound_names(tree: ast.AST) -> set:
    """模块内出现过的所有绑定名(粗粒度: 只看有没有这个名字被绑过)"""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.Global):
            names.update(node.names)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _has_star_import(tree: ast.AST) -> bool:
    return any(isinstance(n, ast.ImportFrom)
               and any(a.name == "*" for a in n.names) for n in ast.walk(tree))


def _dangling_font_calls() -> list:
    """→ ["src/gui/x.py:12 px_fontx(", ...] —— 被调用但模块内未绑定的字形名"""
    bad = []
    for dirpath, dirnames, filenames in os.walk(_SRC):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            tree = ast.parse(open(path, encoding="utf-8").read())
            if _has_star_import(tree):
                continue
            bound = _bound_names(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                    continue
                name = node.func.id
                if _FONT_HINT in name.lower() and name not in bound:
                    rel = os.path.relpath(path, _ROOT).replace(os.sep, "/")
                    bad.append(f"{rel}:{node.lineno} {name}(")
    return bad


@pytest.fixture(scope="session", autouse=True)
def _font_exit_names_must_be_bound():
    """被调用的字体出口名必须在模块内被导入或定义 —— 悬挂即 abort, 故必须先红

    红的方式: 走到这里说明整个套件都不可信(渲染类用例会把进程带走),
    所以直接中止会话并只打**一份**读数 —— 不然 session 级 fixture 会被
    每个用例各报一次(169 条逐字相同的 traceback + 2 秒空跑, 信息量为零)。
    退出码 1 = 失败, 与普通红灯在 CI 上等价。
    """
    bad = _dangling_font_calls()
    if bad:
        pytest.exit(
            "字体出口名悬挂(模块内没有 import/定义) —— 这类名字一旦在 paintEvent "
            "等虚函数里被调到, 整个进程会消失(没装自定义 excepthook 的宿主下实测 "
            "exit 127、无 summary), 后面的门禁根本没机会报红。"
            "请补 import 或改回正确名字:\n  " + "\n  ".join(bad), returncode=1)

# ══════════════════════════════════════════════════════════
#  QApplication 必须活满整个会话(Qt6 迁移时登记)
# ══════════════════════════════════════════════════════════
# 症状: Qt6 下把 `test_chat_theme_switch.py` 和 `test_toast_pet_surfaces.py`
#   放同一个 pytest 进程里跑, 后者的 4 个淡入淡出用例全红 —— 但单独跑
#   `pytest tests/test_toast_pet_surfaces.py` 是 23 passed。红的方式很怪:
#   `QPropertyAnimation.state()` 报 `Running`, 而 `currentTime()` 恒为 0、
#   finished 永不发射(`_fade_anim` 不回收、opacity 卡在 0.3);
#   同一进程里连**裸** QPropertyAnimation(无 parent、无样式)也一样不推进,
#   而 `QTimer` 照常触发。
#
# 根因(实测): 每个测试文件各有一个 `scope="module"` 的 `qapp` fixture, 都是
#   `QApplication.instance() or QApplication([])`。模块收尾时那个强引用归零,
#   PyQt 就把 C++ QApplication 析构掉(用插件在 setup/teardown 打点可看到
#   实例地址在文件边界处变化、中间出现 `None`), 下一个模块再新建一个。Qt6
#   的统一动画计时器(QUnifiedTimer)是按 QApplication 生命期挂的, app 换一个
#   之后新建的动画能 `start()`、能进 Running, 但计时器再不走时间。
#   对照实验: 用插件在 sessionstart 里握住 QApplication 不放,
#   `theme_switch + toast_pet` 两组从 4 failed 变成 51 passed。
#
# 修法: 在这里用 session 级 autouse fixture 把 app 造出来并**一直握住**,
#   模块级 `qapp` 变成 `QApplication.instance()` 的只读借用, 生命周期不再随
#   文件结束而断。不改各个测试文件里的 `qapp`(它们本来就先用 instance())。
_QT_APP = None


@pytest.fixture(scope="session", autouse=True)
def _qt_app_lives_for_the_whole_session():
    """整个会话共用一个 QApplication, 且由本 fixture 持有强引用

    作用域必须盖过所有模块级 `qapp`: 只要这里松手, 模块收尾又可能把它析构,
    动画计时器就再断一次。非 Qt 用例($找不到 QApplication 的纯逻辑文件)不付
    代价 —— 构造一个 offscreen QApplication 是毫秒级, 而且本仓大部分文件都要它。
    """
    global _QT_APP
    from PyQt6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    # 视觉语言 v2(2026-11-01): 随包字体注册 —— 离屏门禁必须与真机同一套字体
    # 度量, 否则文楷生效后像素基线就是两把尺子。必须赶在**任何**控件构建前。
    from src.gui.fonts import register_bundled_fonts
    register_bundled_fonts()
    yield _QT_APP
    # 故意不 del: 会话结束后进程即退, 这里把引用交还给解释器收尾即可;
    # 若在 sessionfinish 前后析构, Qt 侧还会再经历一次"app 没了"的状态。


# ══════════════════════════════════════════════════════════
#  配对探针按需开关(12c 后半, 2026-09-21)
# ══════════════════════════════════════════════════════════
# tests/test_pairwise_probe.py 的同进程渲染探针要真开窗抓帧(windows 平台),
# 3 语境一轮 ≈ 十几秒 —— 平时全量不付这份时间: 默认 skip, 收口批次显式
# `pytest --probe` 才跑。走 conftest 钩子而不是 pytest.ini 的 addopts
# (pytest.ini 只放 testpaths 与 markers 文档, 不放 addopts):
# skip 在摘要里可见("N skipped"), 不静默。
# marker 的注册/文档统一在 pytest.ini 的 [pytest] markers, 这里不再重复
# addinivalue_line(重复注册会让 `pytest --markers` 同一个 marker 出现两次)。
def pytest_addoption(parser):
    parser.addoption("--probe", action="store_true", default=False,
                     help="跑同进程配对探针(test_pairwise_probe.py, 默认 skip)")


# ══════════════════════════════════════════════════════════
#  冒烟档的收集过滤(`pytest -m smoke`)
# ══════════════════════════════════════════════════════════
# `-m` 是**收集之后**才筛的(pytest 先收全量再挑)。本仓 155 个测试文件全收一遍
# 实测 3.2s, 选中的那 22 条本身要 11s 上下 —— 相加贴着 15s 预算, 一次冷启动抖动
# 就超(实测同一条命令: 首跑 14.3s / 挂钟 16.5s, 紧接着再跑 11.3s / 13.5s)。
# 这里按"这个文件里有没有 smoke 标记"在收集期直接跳过: 3.2s → 1.7s, 整档稳定 ~10s。
#
# 口径: 只跳过**不含** `pytest.mark.smoke` 字面量的 `test_*.py` 文件; 目录与
#   conftest 一律走默认逻辑 —— 跳过 `tests/conftest.py` 会连带丢掉那批 autouse
#   fixture(日志落 tmp / QApplication 活满整个会话 / 主题归位)。
# 作用域刻意收窄到 `-m` 表达式**恰好等于** smoke:
#   `-m "not smoke"` / `-m "smoke or probe"` 这类组合走原样的全量收集 —— 子串判断
#   会让 "not smoke" 也命中本过滤, 那等于把其余用例**静默藏起来**(隐藏失败用例是
#   本仓明令禁止的), 宁可慢也不能错。
_SMOKE_MARK = "pytest.mark.smoke"


def pytest_ignore_collect(collection_path, config):
    """只有 `-m smoke` 这一档按"文件里有没有 smoke 标记"预先跳过

    返回 True = 不收集这个路径(None = 走 pytest 默认判定)。
    """
    if (config.getoption("-m", default="") or "").strip() != "smoke":
        return None
    name = Path(str(collection_path)).name
    if not (name.startswith("test_") and name.endswith(".py")):
        return None
    try:
        text = Path(str(collection_path)).read_text(encoding="utf-8")
    except OSError:
        return None
    return _SMOKE_MARK not in text


def pytest_collection_modifyitems(config, items):
    if config.getoption("--probe"):
        return
    skip_probe = pytest.mark.skip(reason="配对探针按需跑: pytest --probe")
    for item in items:
        if "probe" in item.keywords:
            item.add_marker(skip_probe)


@pytest.fixture
def memory_prompt_base():
    """记忆注入正例使用完整人设。几个字的占位底座会触发 600 token 下限。"""
    from config.default_personas import DEFAULT_PERSONAS
    return next(p["system_prompt"] for p in DEFAULT_PERSONAS if p["name"] == "银狼")
