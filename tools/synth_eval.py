"""Generate several synthetic apps and score the full pipeline (all weeks, cumulative) on each.

Usage: python tools/synth_eval.py [--apps 5] [--reports-per-week 1500] [--out synth-out]

Reports, per app and overall:
* pairwise / B-cubed F1 of the final issue assignment against the generator's truth;
* errors broken down by issue pattern (which kinds of issue get split or merged);
* identity across releases: for each evolved issue, whether pre- and post-change reports share one issue.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from crashcat.evaluation import score, split_and_merge_errors  # noqa: E402
from crashcat.fingerprint import GroupingConfig  # noqa: E402
from crashcat.session import Session  # noqa: E402
from synth import Generator  # noqa: E402


def evaluate_app(seed: int, out: str, per_week: int, weeks: int = 4, verbose: bool = False,
                 config: GroupingConfig = GroupingConfig()):
    gen = Generator(seed, weeks)
    d = os.path.join(out, f"app{seed}")
    gen.generate(d, per_week)
    truth, pattern, evolution = {}, {}, {}
    with open(os.path.join(d, "truth.tsv"), encoding="utf-8") as f:
        for line in f:
            rid, key, pat, evo = line.rstrip("\n").split("\t")
            truth[rid], pattern[key], evolution[key] = key, pat, evo

    s = Session(config)
    for w in range(1, weeks + 1):
        s.load(os.path.join(d, f"week{w}.txt"))
    assigned = {ref.id: issue.id for issue in s.tracker.issues.values() for ref in issue.reports}

    ids = sorted(set(assigned) & set(truth))
    missing = len(set(truth) - set(assigned))        # truth reports that were not grouped (should be 0)
    pred = [assigned[i] for i in ids]
    true = [truth[i] for i in ids]
    sc = score(pred, true)
    splits, merges = split_and_merge_errors(pred, true)
    split_by_pattern = Counter(pattern[k] for k in splits)
    merge_by_pattern = Counter(pattern[k] for group in merges.values() for k in group)

    evolved = {k for k, e in evolution.items() if e != "-"}
    kept = Counter()
    total = Counter()
    for k in evolved:
        issues = {assigned[i] for i in ids if truth[i] == k}
        if issues:
            total[evolution[k]] += 1
            kept[evolution[k]] += len(issues) == 1
    if verbose:
        for k, groups in splits.items():
            print(f"    SPLIT {k} ({pattern[k]}, {evolution[k]}): {dict(groups)}")
        for g, keys in merges.items():
            print(f"    MERGE {g}: {[(k, pattern[k]) for k in keys]}")
    return gen.app.pkg, sc, missing, split_by_pattern, merge_by_pattern, kept, total


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apps", type=int, default=5)
    ap.add_argument("--first-seed", type=int, default=1)
    ap.add_argument("--reports-per-week", type=int, default=1500)
    ap.add_argument("--out", default="synth-out")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--k", type=int, default=GroupingConfig().k_units, help="app units in the signature (experiment)")
    args = ap.parse_args()

    f1s, b3s = [], []
    all_split, all_merge, all_kept, all_total = Counter(), Counter(), Counter(), Counter()
    print(f"{'seed':>4} {'app':24s} | issues pred/true | pair P  pair R  pair F1 | B3 F1 | missing")
    for seed in range(args.first_seed, args.first_seed + args.apps):
        pkg, sc, missing, sp, mg, kept, total = evaluate_app(seed, args.out, args.reports_per_week, verbose=args.verbose,
                                                             config=GroupingConfig(k_units=args.k))
        print(f"{seed:>4} {pkg:24s} | {sc.n_pred:4d}/{sc.n_true:<4d}       | {sc.pair_p:.3f}  {sc.pair_r:.3f}  "
              f"{sc.pair_f1:.3f}  | {sc.b3_f1:.3f} | {missing}")
        f1s.append(sc.pair_f1)
        b3s.append(sc.b3_f1)
        all_split += sp
        all_merge += mg
        all_kept += kept
        all_total += total
    print(f"\nmean pairwise F1 {sum(f1s) / len(f1s):.3f}   mean B3 F1 {sum(b3s) / len(b3s):.3f}")
    print(f"split issues by pattern:  {dict(all_split)}")
    print(f"merged issues by pattern: {dict(all_merge)}")
    print("identity kept across release change: " +
          ", ".join(f"{k} {all_kept[k]}/{all_total[k]}" for k in sorted(all_total)))


if __name__ == "__main__":
    main()
