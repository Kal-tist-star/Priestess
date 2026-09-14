"""crash.log 的轮转(T8) —— 纯文件行为, 不 import Qt、不 import main

`main.py` 的 `excepthook` 从 2026-06-03 起就是 `open(..., "a")` **无轮转**: 实测
2,315,326 字节 / 7893 条"未捕获的异常"。异常路径上的日志**必须**自己封顶, 因为
它是用户报障前最后一次运行的现场 —— 涨到没人打得开就等于没有。

落点选在 `src/utils/logger.py`(与 `logs/puresis.log` 那条 RotatingFileHandler 并列),
而不是 `main.py` 里: main.py 一 import 就 `ctypes.CDLL` 预载 torch 的 DLL, 拿它当
被测量的宿主太贵, 也会把"轮转对不对"和"torch 装没装"绑在一起。

口径(与 logs/puresis.log 的 5MB×5 **刻意不同**): **只留一份 `.1`**。这是现场快照,
不是审计流水 —— 留五份只会让人不知道该看哪份。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MAX = 200                      # 测试用的小阈值


def _exc(msg="boom-测试"):
    """抓一份真的 exc_info —— 不手搓三元组, 免得断的是自己造的假数据"""
    try:
        raise ValueError(msg)
    except ValueError:
        return sys.exc_info()


def _read(p):
    return p.read_text(encoding="utf-8") if p.exists() else None


def test_under_the_limit_just_appends(tmp_path):
    """没到阈值 ⇒ 原地追加, 不产生 .1"""
    from src.utils.logger import rotate_crash_log, write_crash_log
    log = tmp_path / "crash.log"
    log.write_text("早先的那条\n", encoding="utf-8")

    # 先单独断返回值("真轮转了没有")—— 它得在**追加之前**量, 因为追加完之后
    # 这份自己就超过 200 字节了(第一版就写错在这儿, 报的是"没到阈值却报轮转了")
    assert rotate_crash_log(log, MAX) is False, "没到阈值却报'轮转了'"

    write_crash_log(tmp_path, *_exc("甲"), max_bytes=MAX)

    body = _read(log)
    assert "早先的那条" in body, "旧内容被覆盖了 —— 没到阈值时必须是追加"
    assert "甲" in body and "ValueError" in body, "新那条 traceback 没落盘"
    assert not (tmp_path / "crash.log.1").exists(), \
        "没到阈值就轮转了 —— 会把现场提前挪走"


def test_the_threshold_is_exact_at_the_byte(tmp_path):
    """阈值判据得**逐字节**钉住 —— 差一格(MAX-1 就轮 / MAX 不轮)必须被打红

    ⚠️ 这条是变异 M6 逼出来的: 第一版把"正好到阈值"写成 `write_text("甲"*MAX)`,
    而 "甲" 在 UTF-8 里是 **3 字节** ⇒ 实际 600 字节, 边界根本没碰到, 于是把
    `os.path.getsize(path) < max_bytes` 改成 `<=` 全绿存活。**用字节造字节**。
    """
    from src.utils.logger import rotate_crash_log
    log = tmp_path / "crash.log"

    log.write_bytes(b"a" * (MAX - 1))
    assert rotate_crash_log(log, MAX) is False, \
        f"差一个字节({MAX - 1})就轮转了 —— 阈值判据偏了一格"
    log.write_bytes(b"a" * MAX)
    assert rotate_crash_log(log, MAX) is True, f"正好 {MAX} 字节也该轮转"


def test_over_the_limit_rotates_and_keeps_exactly_one_backup(tmp_path):
    """到了阈值 ⇒ 旧的整份改名 .1, 新的从头写; 连轮两次仍只有一份 .1"""
    from src.utils.logger import write_crash_log
    log = tmp_path / "crash.log"
    bak = tmp_path / "crash.log.1"
    log.write_bytes(b"a" * MAX)                            # 正好到阈值

    write_crash_log(tmp_path, *_exc("乙"), max_bytes=MAX)

    assert _read(bak) == "a" * MAX, ".1 里不是被换下来的那一份"
    body = _read(log)
    assert "乙" in body, "新那条没写进 crash.log"
    # "没轮转"会留下一个以旧内容**开头**的文件; 轮转了则一定以时间戳行开头。
    # (别用 `"a" not in body` —— traceback 里本来就有大把字母 a。)
    assert not body.startswith("a"), "crash.log 仍以旧内容开头 —— 没轮转, 只是追加了"

    log.write_bytes(b"c" * MAX)                            # 再来一轮
    write_crash_log(tmp_path, *_exc("丁"), max_bytes=MAX)
    assert _read(bak) == "c" * MAX, "第二轮的 .1 没被覆盖 —— 变成留多份了"
    assert len([p for p in tmp_path.iterdir() if p.name.startswith("crash.log")]) == 2, \
        "crash.log* 的份数不是 2 —— 轮转产生了额外的文件"


def test_first_ever_crash_creates_the_file(tmp_path):
    """从来没崩过(没有 crash.log)⇒ 建出来写一条, 不许抛"""
    from src.utils.logger import write_crash_log
    write_crash_log(tmp_path, *_exc("初次"), max_bytes=MAX)
    assert "初次" in _read(tmp_path / "crash.log")


def test_oversized_existing_file_is_rotated_before_writing(tmp_path):
    """阈值是**按字节**判的, 不是按行数/条数 —— 一条超长 traceback 也要认得出来"""
    from src.utils.logger import write_crash_log
    log = tmp_path / "crash.log"
    log.write_bytes(b"x" * (MAX + 1))                      # 无换行的纯字节

    write_crash_log(tmp_path, *_exc("超长"), max_bytes=MAX)

    assert _read(tmp_path / "crash.log.1") == "x" * (MAX + 1)
    assert "超长" in _read(log)
