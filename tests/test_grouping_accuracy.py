"""Grouping accuracy claims from EXPERIMENTS.md / DESIGN.md, asserted with a safety margin."""
import os
import sys

from conftest import data_file, requires_data
from crashcat.evaluation import load_labelled, score, stratified_halves
from crashcat.session import group_reports

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))


@requires_data
def test_labelled_sample_f1():
    reports, labels = load_labelled(str(data_file("labelled-sample.txt")))
    assert len(reports) == 500 and len(set(labels)) == 37
    s = score(group_reports(reports), labels)
    assert s.pair_f1 >= 0.98 and s.b3_f1 >= 0.98


@requires_data
def test_validate_half_f1():
    reports, labels = load_labelled(str(data_file("labelled-sample.txt")))
    _, validate = stratified_halves(labels, [r.id for r in reports])
    sub = [reports[i] for i in validate]
    assert score(group_reports(sub), [labels[i] for i in validate]).pair_f1 >= 0.98


def test_synthetic_other_apps_generalise(tmp_path):
    """Unseen apps: different package, class names, exceptions, wrappers, release renames, messy files."""
    from synth_eval import evaluate_app
    f1s = []
    for seed in (201, 202, 203):
        _, sc, missing, _, _, kept, total = evaluate_app(seed, str(tmp_path), per_week=500)
        assert missing == 0
        f1s.append(sc.pair_f1)
        assert sum(kept.values()) >= 0.8 * sum(total.values())   # identity survives most release changes
    assert sum(f1s) / len(f1s) >= 0.9
