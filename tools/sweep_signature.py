"""Sweep exact-signature variants on the labelled sample (Phase 4 experiments).

Usage: python tools/sweep_signature.py data/labelled-sample.txt [--errors]
Selection is made on the *tune* half; *validate* is reported alongside to show it holds up.
"""
from __future__ import annotations

import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from crashcat.appframes import infer_app_prefixes  # noqa: E402
from crashcat.evaluation import load_labelled, score, split_and_merge_errors, stratified_halves  # noqa: E402
from crashcat.fingerprint import GroupingConfig, extract_features  # noqa: E402

BASE = GroupingConfig(k_units=1, use_template=False, use_fatal=False, collapse_classes=True,
                      extend_on_accessor=False)
VARIANTS = {
    "frames K=1 (no collapse)": replace(BASE, collapse_classes=False),
    "frames K=2 (no collapse)": replace(BASE, collapse_classes=False, k_units=2),
    "units K=1": BASE,
    "units K=2": replace(BASE, k_units=2),
    "units K=3": replace(BASE, k_units=3),
    "units K=1 +tpl": replace(BASE, use_template=True),
    "units K=2 +tpl": replace(BASE, k_units=2, use_template=True),
    "units K=1 +tpl +fatal": replace(BASE, use_template=True, use_fatal=True),
    "units K=2 +tpl +fatal": replace(BASE, k_units=2, use_template=True, use_fatal=True),
    "units K=1 +tpl +fatal +accessor": replace(BASE, use_template=True, use_fatal=True, extend_on_accessor=True),
    "units K=2 +tpl +fatal +accessor": replace(BASE, k_units=2, use_template=True, use_fatal=True,
                                               extend_on_accessor=True),
}


def main() -> None:
    reports, labels = load_labelled(sys.argv[1])
    prefixes = infer_app_prefixes(reports)
    tune, validate = stratified_halves(labels, [r.id for r in reports])
    print(f"app prefixes inferred: {prefixes}\n")
    print(f"{'variant':34s} | tune: groups P R F1 B3 | validate: groups P R F1 B3")
    for name, cfg in VARIANTS.items():
        sigs = [extract_features(r, prefixes, cfg).signature(cfg) for r in reports]
        cells = []
        for idx in (tune, validate):
            s = score([sigs[i] for i in idx], [labels[i] for i in idx])
            cells.append(f"{s.n_pred:3d} {s.pair_p:.3f} {s.pair_r:.3f} {s.pair_f1:.3f} {s.b3_f1:.3f}")
        print(f"{name:34s} | {cells[0]} | {cells[1]}")
        if "--errors" in sys.argv:
            splits, merges = split_and_merge_errors([sigs[i] for i in tune], [labels[i] for i in tune])
            for issue, groups in sorted(splits.items()):
                print(f"      SPLIT {issue}: {[f'{n}x {g[:90]}' for g, n in groups.items()]}")
            for group, issues in merges.items():
                print(f"      MERGE {dict(issues)} <- {group[:110]}")


if __name__ == "__main__":
    main()
