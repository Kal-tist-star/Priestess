"""Collect a separate cProfile trace in a disposable perf_gui archive."""
import cProfile
import os
import pstats
from pathlib import Path

if __name__ == "__main__":
    from perf_gui import measure

    profiler = cProfile.Profile()
    profiler.runcall(measure, "startup")
    logs = Path(os.environ["PURESIS_LOG_DIR"])
    profiler.dump_stats(str(logs / "startup.prof"))
    with (logs / "profile.txt").open("w", encoding="utf8") as output:
        stats = pstats.Stats(profiler, stream=output).strip_dirs()
        stats.sort_stats("cumulative").print_stats(50)
        stats.sort_stats("time").print_stats(25)
