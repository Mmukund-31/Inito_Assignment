"""Clustering quality metrics and labelled-data loading (used by tools/ and tests, not by the app).

Metrics, all computed from a contingency table in O(n):
* pairwise precision/recall/F1: over all pairs of reports, "same predicted group" vs "same true issue".
  Precision drops when different issues are merged, recall when one issue is split.
* B-cubed precision/recall/F1: per-report average; less dominated by the biggest issues.
* ARI (adjusted Rand index): chance-corrected agreement, 1.0 = perfect.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Hashable, Sequence

from .model import Report
from .parser import iter_blocks, open_text, parse_block

_ISSUE_FIELD = re.compile(r"^\s*issue_id\s*:\s*(\S+)", re.IGNORECASE)


def load_labelled(path: str) -> tuple[list[Report], list[str]]:
    """Valid reports of a labelled file and their `issue_id` labels (same order)."""
    reports, labels = [], []
    with open_text(path) as f:
        for rid, body in iter_blocks(f):
            pb = parse_block(rid, body)
            label = next((m.group(1) for l in body if (m := _ISSUE_FIELD.match(l))), None)
            if pb.is_valid and label:
                reports.append(pb.report)
                labels.append(label)
    return reports, labels


def _pairs(n: int) -> int:
    return n * (n - 1) // 2


@dataclass
class Scores:
    pair_p: float
    pair_r: float
    pair_f1: float
    b3_p: float
    b3_r: float
    b3_f1: float
    ari: float
    n_pred: int
    n_true: int

    def row(self) -> str:
        return (f"{self.n_pred:5d} | {self.pair_p:.3f} | {self.pair_r:.3f} | {self.pair_f1:.3f} | "
                f"{self.b3_f1:.3f} | {self.ari:.3f}")


def _f1(p: float, r: float) -> float:
    return 2 * p * r / (p + r) if p + r else 0.0


def score(pred: Sequence[Hashable], truth: Sequence[Hashable]) -> Scores:
    assert len(pred) == len(truth)
    n = len(pred)
    joint = Counter(zip(pred, truth))
    pred_sizes, true_sizes = Counter(pred), Counter(truth)

    tp = sum(_pairs(c) for c in joint.values())
    pred_pairs = sum(_pairs(c) for c in pred_sizes.values())
    true_pairs = sum(_pairs(c) for c in true_sizes.values())
    p = tp / pred_pairs if pred_pairs else 1.0
    r = tp / true_pairs if true_pairs else 1.0

    # B-cubed: for each item, |pred cluster ∩ true cluster| / |pred cluster| (precision) and / |true| (recall)
    b3p = sum(c * c / pred_sizes[pc] for (pc, _), c in joint.items()) / n if n else 1.0
    b3r = sum(c * c / true_sizes[tc] for (_, tc), c in joint.items()) / n if n else 1.0

    total = _pairs(n)
    expected = pred_pairs * true_pairs / total if total else 0.0
    max_index = (pred_pairs + true_pairs) / 2
    ari = (tp - expected) / (max_index - expected) if max_index != expected else 1.0

    return Scores(p, r, _f1(p, r), b3p, b3r, _f1(b3p, b3r), ari, len(pred_sizes), len(true_sizes))


def split_and_merge_errors(pred: Sequence[Hashable], truth: Sequence[Hashable]):
    """Error analysis. Returns (splits, merges):
    splits: true issue -> Counter of predicted groups it was spread over (only if > 1)
    merges: predicted group -> Counter of true issues it contains (only if > 1)."""
    by_true: dict = defaultdict(Counter)
    by_pred: dict = defaultdict(Counter)
    for p, t in zip(pred, truth):
        by_true[t][p] += 1
        by_pred[p][t] += 1
    splits = {t: c for t, c in by_true.items() if len(c) > 1}
    merges = {p: c for p, c in by_pred.items() if len(c) > 1}
    return splits, merges


def stratified_halves(labels: Sequence[str], ids: Sequence[str]) -> tuple[list[int], list[int]]:
    """Deterministic tune/validate split: within each issue, reports sorted by ID alternate between
    the halves, so both halves contain every issue (including the confusable pairs)."""
    by_issue: dict = defaultdict(list)
    for i, (label, rid) in enumerate(zip(labels, ids)):
        by_issue[label].append((rid, i))
    tune, validate = [], []
    for members in by_issue.values():
        for k, (_, i) in enumerate(sorted(members)):
            (tune if k % 2 == 0 else validate).append(i)
    return sorted(tune), sorted(validate)
