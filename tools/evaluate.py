"""Score grouping strategies against a labelled file.

Usage:
    python tools/evaluate.py data/labelled-sample.txt            # table of all strategies
    python tools/evaluate.py data/labelled-sample.txt --errors crashcat   # error analysis for one

Columns: groups | pairwise P | pairwise R | pairwise F1 | B-cubed F1 | ARI, on the full labelled set
and on the tune / validate halves (see crashcat.evaluation.stratified_halves).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from typing import Callable

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from crashcat.evaluation import load_labelled, score, split_and_merge_errors, stratified_halves  # noqa: E402
from crashcat.model import Report  # noqa: E402

Strategy = Callable[[list[Report]], list[str]]


# ---------- baselines ----------

def full_trace_hash(reports: list[Report]) -> list[str]:
    """Identical trace text (whitespace-normalised) = same issue."""
    return [hashlib.sha1(" ".join(r.trace_text.split()).encode()).hexdigest() for r in reports]


def stack_hash(reports: list[Report]) -> list[str]:
    """Conventional stack hashing: exception types plus every frame's class.method, with line numbers
    and messages removed (the usual first fix for raw-text hashing)."""
    return [hashlib.sha1("|".join(f"{l.type}:" + ",".join(f.symbol for f in l.frames)
                                  for l in r.trace.chain).encode()).hexdigest() for r in reports]


def top_frame(reports: list[Report]) -> list[str]:
    """Top-most frame of the outermost exception, without line number."""
    return [r.trace.chain[0].frames[0].symbol if r.trace.chain[0].frames else r.trace.chain[0].type
            for r in reports]


def type_and_message(reports: list[Report]) -> list[str]:
    """Outermost exception type + its raw message."""
    return [f"{r.trace.chain[0].type}: {r.trace.chain[0].message}" for r in reports]


def type_and_digitless_message(reports: list[Report]) -> list[str]:
    """Outermost exception type + message with digits removed (a common quick fix)."""
    return [f"{r.trace.chain[0].type}: {re.sub(r'[0-9]+', '#', r.trace.chain[0].message)}" for r in reports]


def strategies() -> dict[str, Strategy]:
    s: dict[str, Strategy] = {
        "baseline: full-trace hash": full_trace_hash,
        "baseline: stack hash (no line no.)": stack_hash,
        "baseline: top frame": top_frame,
        "baseline: type + message": type_and_message,
        "baseline: type + digitless msg": type_and_digitless_message,
    }
    try:  # the real algorithm, once it exists
        from crashcat.session import group_reports
        s["crashcat"] = group_reports
    except ImportError:
        pass
    return s


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("labelled")
    ap.add_argument("--errors", metavar="STRATEGY", help="print split/merged issues for a strategy (substring)")
    args = ap.parse_args()

    reports, labels = load_labelled(args.labelled)
    tune, validate = stratified_halves(labels, [r.id for r in reports])
    print(f"{len(reports)} labelled reports, {len(set(labels))} issues; tune={len(tune)} validate={len(validate)}\n")
    header = f"{'strategy':32s} | {'subset':8s} | groups | pair P | pair R | pairF1 | B3 F1 | ARI"
    print(header)
    print("-" * len(header))
    for name, fn in strategies().items():
        for subset_name, idx in (("all", range(len(reports))), ("tune", tune), ("validate", validate)):
            sub = [reports[i] for i in idx]
            pred = fn(sub)
            print(f"{name:32s} | {subset_name:8s} | {score(pred, [labels[i] for i in idx]).row()}")

    if args.errors:
        name = next(n for n in strategies() if args.errors in n)
        pred = strategies()[name](reports)
        splits, merges = split_and_merge_errors(pred, labels)
        print(f"\n== {name}: {len(splits)} split issues, {len(merges)} merged groups")
        for issue, groups in sorted(splits.items()):
            print(f"SPLIT {issue}: {dict(groups)}")
        for group, issues in merges.items():
            print(f"MERGE {str(group)[:150]}: {dict(issues)}")


if __name__ == "__main__":
    main()
