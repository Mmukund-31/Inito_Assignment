"""Adversarial grouping scenarios (tools/adversarial.py) with known expected assignments.

Every scenario must be grouped exactly as expected, except the two documented limitations, whose
current (wrong) outcome is pinned so that any change in behaviour is noticed.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from adversarial import SCENARIOS, run  # noqa: E402

EXPECTED_LIMITATIONS = {
    # helper throws the same exception and message for two callers: merged (DESIGN.md, section 1)
    "same helper, same message, different callers": (1, 0),
    # class, method and caller renamed at once: no shared context left, so split (DESIGN.md, section 3)
    "rename, caller also renamed": (0, 1),
}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s.name for s in SCENARIOS])
def test_adversarial_scenario(scenario):
    result = run(scenario)
    if scenario.limitation:
        assert (result.false_merges, result.false_splits) == EXPECTED_LIMITATIONS[scenario.name]
    else:
        assert (result.false_merges, result.false_splits) == (0, 0), result.assignment


def test_limitations_are_listed():
    assert {s.name for s in SCENARIOS if s.limitation} == set(EXPECTED_LIMITATIONS)
