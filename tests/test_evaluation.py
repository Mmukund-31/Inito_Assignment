import pytest

from crashcat.evaluation import score, split_and_merge_errors, stratified_halves


def test_perfect_grouping():
    s = score(["a", "a", "b"], [1, 1, 2])
    assert (s.pair_p, s.pair_r, s.pair_f1, s.b3_f1, s.ari) == (1, 1, 1, 1, 1)


def test_merging_everything_hurts_precision_not_recall():
    s = score(["x"] * 4, [1, 1, 2, 2])
    assert s.pair_r == 1 and s.pair_p == pytest.approx(2 / 6)


def test_splitting_everything_hurts_recall_not_precision():
    s = score(["a", "b", "c", "d"], [1, 1, 2, 2])
    assert s.pair_p == 1 and s.pair_r == 0


def test_bcubed_by_hand():
    # pred {0,1,2} {3}; truth {0,1} {2,3}
    s = score(["a", "a", "a", "b"], [1, 1, 2, 2])
    assert s.b3_p == pytest.approx((2 / 3 + 2 / 3 + 1 / 3 + 1) / 4)
    assert s.b3_r == pytest.approx((1 + 1 + 1 / 2 + 1 / 2) / 4)


def test_error_analysis():
    splits, merges = split_and_merge_errors(["a", "b", "c", "c"], [1, 1, 2, 3])
    assert set(splits) == {1} and set(merges) == {"c"}


def test_stratified_halves_cover_every_issue():
    labels = ["x"] * 5 + ["y"] * 2
    tune, val = stratified_halves(labels, [f"r{i}" for i in range(7)])
    assert sorted(tune + val) == list(range(7))
    assert {labels[i] for i in tune} == {labels[i] for i in val} == {"x", "y"}
