"""Scale benchmark: how long does one weekly file take, and how much memory, as it grows?

Builds a file N times the size of a real (or synthetic) week by repeating its blocks with rewritten
report IDs (so they are not duplicates) and user IDs spread over N times as many users. The content
of every trace stays realistic. Then loads it into a fresh Session and reports time and peak memory.

    python tools/bench.py --source data/reports-week1.txt --scales 1 10 50
    python tools/bench.py --scales 1 10 --memory        # peak memory via tracemalloc (slower)
    python tools/bench.py --scales 10 --profile         # top functions by cumulative time
"""
from __future__ import annotations

import argparse
import cProfile
import gc
import io
import os
import pstats
import re
import sys
import time
import tracemalloc

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from crashcat.session import Session  # noqa: E402

HEADER = re.compile(r"^(=== report )(\S+)( ===)", re.M)
USER = re.compile(r"^(user: )(\S+)", re.M)


def build(source: str, scale: int, out: str) -> int:
    """Write `scale` copies of `source` to `out`, rewriting report and user IDs. Returns bytes written."""
    with open(source, encoding="utf-8", errors="replace") as f:
        text = f.read()
    with open(out, "w", encoding="utf-8", newline="") as f:
        for k in range(scale):
            copy = HEADER.sub(lambda m: f"{m.group(1)}{m.group(2)}_{k}{m.group(3)}", text)
            # each copy brings mostly new users, as a bigger user base would
            copy = USER.sub(lambda m: f"{m.group(1)}{m.group(2)}_{k % max(1, scale)}", copy)
            f.write(copy)
            f.write("\n")
    return os.path.getsize(out)


def run(path: str, memory: bool, profile: bool) -> dict:
    gc.collect()
    if memory:
        tracemalloc.start()
    prof = cProfile.Profile() if profile else None
    t0 = time.perf_counter()
    if prof:
        prof.enable()
    s = Session()
    summary = s.load(path)
    if prof:
        prof.disable()
    elapsed = time.perf_counter() - t0
    result = {"seconds": elapsed, "reports": summary.added, "issues": len(s.tracker.issues),
              "invalid": summary.invalid, "duplicates": summary.duplicates}
    if memory:
        retained, peak = tracemalloc.get_traced_memory()      # `s` is still alive here
        tracemalloc.stop()
        result["peak_mb"] = peak / 2**20
        result["retained_mb"] = retained / 2**20
    if prof:
        buf = io.StringIO()
        pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(18)
        result["profile"] = buf.getvalue()
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="data/reports-week1.txt")
    ap.add_argument("--scales", type=int, nargs="+", default=[1, 10])
    ap.add_argument("--out", default="bench-out")
    ap.add_argument("--memory", action="store_true", help="measure peak Python memory (tracemalloc; ~2x slower)")
    ap.add_argument("--profile", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    print(f"{'scale':>5} {'MB in':>8} {'reports':>9} {'issues':>6} {'seconds':>8} {'reports/s':>10}"
          + (f" {'peak MB':>8} {'kept MB':>8} {'B/report kept':>13}" if args.memory else ""))
    for scale in args.scales:
        path = os.path.join(args.out, f"week-x{scale}.txt")
        size = build(args.source, scale, path)
        r = run(path, args.memory, args.profile)
        line = (f"{scale:>5} {size / 2**20:>8.1f} {r['reports']:>9} {r['issues']:>6} {r['seconds']:>8.1f} "
                f"{r['reports'] / r['seconds']:>10.0f}")
        if args.memory:
            line += (f" {r['peak_mb']:>8.1f} {r['retained_mb']:>8.1f}"
                     f" {r['retained_mb'] * 2**20 / max(1, r['reports']):>13.0f}")
        print(line, flush=True)
        if args.profile:
            print(r["profile"])
        os.remove(path)


if __name__ == "__main__":
    main()
