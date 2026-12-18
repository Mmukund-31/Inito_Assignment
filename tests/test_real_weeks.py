"""End-to-end on the supplied weekly files: statuses and identity that can be checked by hand."""
import pytest

from conftest import data_file, requires_data
from crashcat.session import Session


@pytest.fixture(scope="module")
def history():
    """Session after each week, plus a snapshot of every issue's status after each week."""
    s = Session()
    statuses, summaries = [], []
    for w in range(1, 5):
        summaries.append(s.load(str(data_file(f"reports-week{w}.txt"))))
        statuses.append({i.id: i.status(s.current) for i in s.tracker.issues.values()})
    return s, statuses, summaries


def issue_with(s, text):
    found = [i for i in s.tracker.issues.values() if text in i.title or any(text in sig for sig in i.signatures)]
    assert len(found) == 1, (text, [i.title for i in found])
    return found[0]


@requires_data
def test_summaries(history):
    _, _, summaries = history
    assert [(x.added, x.duplicates, x.invalid) for x in summaries] == [
        (5525, 54, 19), (6275, 71, 19), (6272, 52, 19), (6338, 76, 19)]


@requires_data
def test_regressions_come_back(history):
    s, statuses, _ = history
    # ThemeManager.apply occurs in weeks 1, 3 and 4 (grep counts 171 / 0 / 234 / 396).
    theme = issue_with(s, "ThemeManager")
    assert [st.get(theme.id) for st in statuses] == ["new", "quiet", "back", "ongoing"]
    # ExifReader is absent from release 4.2.0 but returns with 4.3.0, which already ships in week 2,
    # so per *file* it never goes quiet (counts 124 / 179 / 310 / 324).
    exif = issue_with(s, "ExifReader")
    assert [st.get(exif.id) for st in statuses] == ["new", "ongoing", "ongoing", "ongoing"]


@requires_data
def test_renamed_code_keeps_its_issue(history):
    s, _, _ = history
    draft = issue_with(s, "DraftStore")
    assert any("DraftRepository" in sig for sig in draft.signatures)
    assert int(draft.id[4:]) <= 37                                      # created in week 1, never renumbered
    assert {"4.1.0", "4.2.0", "4.3.0", "4.4.0"} <= set(draft.releases)


@requires_data
def test_exception_type_change_keeps_its_issue(history):
    s, _, _ = history
    merge = issue_with(s, "SyncWorker.mergeRemote")
    assert any("NullPointerException" in sig for sig in merge.signatures)
    assert any("Required value was null" in sig for sig in merge.signatures)


@requires_data
def test_issue_count_and_new_issues(history):
    s, statuses, _ = history
    assert [len(st) for st in statuses] == [37, 39, 40, 40]
    assert sum(1 for v in statuses[0].values() if v == "new") == 37
