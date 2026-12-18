"""Throwaway data-exploration script (Phase 1). Deliberately independent of the app code.

Usage:  python tools/explore.py data/reports-week1.txt [more files...]
        python tools/explore.py --labelled data/labelled-sample.txt

Prints: encoding/line-ending facts, header/field anomalies, duplicate patterns,
planted "trap" reports, and (for the labelled file) how traces vary inside one issue.
The findings are written up in EXPERIMENTS.md, "Phase 1".
"""
from __future__ import annotations

import collections
import re
import sys

HEADER = re.compile(r"^=== report (\S*) ===$")
FRAME_LINE = re.compile(r"^\s+at ")


def blocks(text: str):
    """Yield report blocks as lists of lines (header first). Ignores text before the first header."""
    cur = None
    for line in text.split("\n"):
        if line.startswith("=== report"):
            if cur:
                yield cur
            cur = [line]
        elif cur is not None:
            cur.append(line)
    if cur:
        yield cur


def split_block(block):
    """Return (fields dict, malformed header lines, trace lines) for one block."""
    fields, weird, i = {}, [], 1
    while i < len(block) and block[i].strip():
        m = re.match(r"^(\w+):\s?(.*)$", block[i])
        if m:
            fields[m.group(1)] = m.group(2)
        else:
            weird.append(block[i])
        i += 1
    return fields, weird, [l for l in block[i:] if l.strip()]


def survey(path: str) -> None:
    raw = open(path, "rb").read()
    print(f"===== {path}: {len(raw):,} bytes; BOM={raw.startswith(b'\xef\xbb\xbf')} "
          f"CRLF={raw.count(b'\r\n')} NUL={raw.count(b'\x00')}")
    text = raw.decode("utf-8", "replace")
    problems, times, dup_kind = collections.Counter(), collections.Counter(), collections.Counter()
    seen: dict[str, str] = {}
    for b in blocks(text):
        m = HEADER.match(b[0])
        rid = m.group(1) if m else ""
        fields, weird, trace = split_block(b)
        if not rid:
            problems["empty/malformed header"] += 1
        if weird:
            problems["truncated field line"] += 1
        for k in ("time", "release", "device", "crashed", "user"):
            if not fields.get(k, "").strip():
                problems[f"missing/empty {k}"] += 1
        times[re.sub(r"\d", "9", fields.get("time", "<none>"))] += 1
        if not trace:
            problems["no trace"] += 1
        elif not any(FRAME_LINE.match(l) for l in trace):
            problems["trace without frames"] += 1
        body = "\n".join(b[1:])
        if rid in seen:
            dup_kind["identical copy" if seen[rid] == body else "same id, different content"] += 1
        seen[rid] = body
    print("  problems:", dict(problems))
    print("  duplicates:", dict(dup_kind))
    print("  time shapes:", times.most_common(8))


def labelled(path: str) -> None:
    """How do traces vary inside one labelled issue? Prints distinct app-frame stacks per issue."""
    text = open(path, encoding="utf-8").read()
    by_issue = collections.defaultdict(collections.Counter)
    for b in blocks(text):
        fields, _, trace = split_block(b)
        stack = []
        for line in trace:
            s = line.strip()
            if s.startswith("at "):
                # crude app-frame test, exploration only: not java/android/kotlin/etc.
                if not re.match(r"at (java|javax|kotlin|kotlinx|android|androidx|com\.android|dalvik|"
                                r"libcore|okhttp3|okio|com\.squareup|sun)\.", s):
                    stack.append("   " + re.sub(r":\d+\)", ")", s[3:]))
            elif not s.startswith("..."):
                stack.append(re.sub(r"\d+", "N", s)[:100])
        by_issue[fields.get("issue_id")]["\n".join(stack)] += 1
    for issue in sorted(by_issue, key=str):
        variants = by_issue[issue]
        print(f"===== {issue}: {sum(variants.values())} reports, {len(variants)} distinct stacks")
        for stack, n in variants.most_common(3):
            print(f"  x{n}\n{stack}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--labelled"]:
        labelled(args[1])
    else:
        for p in args:
            survey(p)
