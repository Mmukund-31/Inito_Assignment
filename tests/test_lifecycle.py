"""Issue identity and status across files (assignment section 6) and cumulative statistics."""
from datetime import datetime, timezone

from conftest import report
from crashcat.session import Session

NAN = ("java.lang.IllegalArgumentException: Cannot round NaN value.\n"
       "\tat kotlin.math.MathKt__MathJVMKt.roundToInt(MathJVM.kt:1166)\n"
       "\tat com.driftwood.journal.insights.MoodChart.drawAverage(MoodChart.kt:102)\n"
       "\tat com.driftwood.journal.insights.MoodChart.onDraw(MoodChart.kt:61)\n"
       "\tat android.view.Choreographer.doFrame(Choreographer.java:1207)\n")
TIMEOUT = ("java.net.SocketTimeoutException: timeout\n"
           "\tat okio.SocketAsyncTimeout.newTimeoutException(JvmOkio.kt:146)\n"
           "\tat com.driftwood.journal.sync.SyncClient.push(SyncClient.kt:88)\n"
           "\tat com.driftwood.journal.sync.SyncWorker.doWork(SyncWorker.kt:40)\n")


def status_of(s: Session) -> dict[str, str]:
    """Issue title prefix -> status after the latest file."""
    return {("A" if "MoodChart" in i.title else "B"): i.status(s.current) for i in s.tracker.issues.values()}


def test_assignment_example_table(tmp_file):
    """Exactly the table in section 6 of the assignment."""
    weeks = [
        [("r_01", NAN)],
        [("r_02", NAN), ("r_03", TIMEOUT)],
        [("r_04", TIMEOUT)],
        [("r_05", NAN)],
    ]
    expected = [
        {"A": "new"},
        {"A": "ongoing", "B": "new"},
        {"A": "quiet", "B": "ongoing"},
        {"A": "back", "B": "quiet"},
    ]
    s = Session()
    ids_after_each_week = []
    for n, (week, want) in enumerate(zip(weeks, expected)):
        text = "".join(report(rid=rid, trace=t, crashed="no" if t is TIMEOUT else "yes") for rid, t in week)
        s.load(tmp_file(text, f"week{n + 1}.txt"))
        assert status_of(s) == want, f"after week {n + 1}"
        ids_after_each_week.append({i.title[:20]: i.id for i in s.tracker.issues.values()})
    # stable IDs: A created first and keeps ISS-0001, B keeps ISS-0002
    a = next(i for i in s.tracker.issues.values() if "MoodChart" in i.title)
    b = next(i for i in s.tracker.issues.values() if "SyncClient" in i.title)
    assert (a.id, b.id) == ("ISS-0001", "ISS-0002")
    assert all(d[a.title[:20]] == "ISS-0001" for d in ids_after_each_week)
    assert a.report_count == 3 and b.report_count == 2


def test_ids_stable_across_releases_and_line_shifts(tmp_file):
    s = Session()
    s.load(tmp_file(report("r1", release="4.1.0", trace=NAN), "w1.txt"))
    first_id = next(iter(s.tracker.issues))
    shifted = NAN.replace("MoodChart.kt:102", "MoodChart.kt:131").replace("MoodChart.kt:61", "MoodChart.kt:77")
    s.load(tmp_file(report("r2", release="4.2.0", trace=shifted), "w2.txt"))
    assert list(s.tracker.issues) == [first_id]
    assert s.tracker.issues[first_id].releases == {"4.1.0": 1, "4.2.0": 1}


def test_new_issue_ids_are_sequential_and_never_reused(tmp_file):
    s = Session()
    s.load(tmp_file(report("r1", trace=NAN), "w1.txt"))
    s.load(tmp_file(report("r2", trace=TIMEOUT), "w2.txt"))
    s.load(tmp_file(report("r3", trace=NAN), "w3.txt"))
    assert list(s.tracker.issues) == ["ISS-0001", "ISS-0002"]


def test_cumulative_stats(tmp_file):
    s = Session()
    w1 = (report("r1", time="2026-11-03T10:00:00Z", user="u_1", release="4.1.0", trace=NAN)
          + report("r2", time="2026-11-01T08:00:00Z", user=None, release="4.1.0", trace=NAN))
    w2 = (report("r3", time="2026-11-09T12:00:00Z", user="u_1", release="4.2.0", trace=NAN)
          + report("r4", time="2026-10-30T23:00:00+01:00", user="u_2", release="4.2.0", trace=NAN))   # late upload
    s.load(tmp_file(w1, "w1.txt"))
    s.load(tmp_file(w2, "w2.txt"))
    issue = s.tracker.issues["ISS-0001"]
    assert issue.report_count == 4
    assert issue.users == {"u_1", "u_2"}                        # missing user counts toward reports only
    assert issue.releases == {"4.1.0": 2, "4.2.0": 2}
    # first/last by report time, not by file order; time zones normalised to UTC
    assert issue.first_seen == datetime(2026, 10, 30, 22, 0, tzinfo=timezone.utc)
    assert issue.last_seen == datetime(2026, 11, 9, 12, 0, tzinfo=timezone.utc)
    assert issue.current_users(s.current) == 2 and issue.current_reports(s.current) == 2


def test_invalid_and_duplicate_reports_are_excluded_from_issues(tmp_file):
    s = Session()
    text = report("r1", trace=NAN) + report("r1", trace=NAN) + report("r2", time="yesterday", trace=NAN)
    summary = s.load(tmp_file(text))
    assert (summary.added, summary.duplicates, summary.invalid) == (1, 1, 1)
    assert s.tracker.issues["ISS-0001"].report_count == 1


def test_duplicate_across_files_is_not_counted_again(tmp_file):
    s = Session()
    s.load(tmp_file(report("r1", trace=NAN), "w1.txt"))
    summary = s.load(tmp_file(report("r1", trace=NAN) + report("r9", trace=TIMEOUT), "w2.txt"))
    assert (summary.added, summary.duplicates) == (1, 1)
    assert s.tracker.issues["ISS-0001"].status(s.current) == "quiet"   # its only week-2 report was a duplicate


def test_empty_file_counts_as_a_week(tmp_file):
    s = Session()
    s.load(tmp_file(report("r1", trace=NAN), "w1.txt"))
    summary = s.load(tmp_file("", "w2.txt"))
    assert (summary.added, summary.duplicates, summary.invalid) == (0, 0, 0)
    assert s.tracker.issues["ISS-0001"].status(s.current) == "quiet"
    s.load(tmp_file(report("r2", trace=NAN), "w3.txt"))
    assert s.tracker.issues["ISS-0001"].status(s.current) == "back"


def test_reimporting_identical_file_is_refused_unless_forced(tmp_file):
    s = Session()
    path = tmp_file(report("r1", trace=NAN), "w1.txt")
    s.load(path)
    again = s.load(path)
    assert again.skipped and s.tracker.file_count == 1
    assert s.tracker.issues["ISS-0001"].status(s.current) == "new"
    forced = s.load(path, force=True)
    assert forced.duplicates == 1 and forced.added == 0 and s.tracker.file_count == 2
    assert s.tracker.issues["ISS-0001"].status(s.current) == "quiet"


def test_reset_clears_everything(tmp_file):
    s = Session()
    path = tmp_file(report("r1", trace=NAN), "w1.txt")
    s.load(path)
    s.reset()
    assert not s.tracker.issues and s.tracker.file_count == 0
    summary = s.load(path)                       # same file and same IDs are fresh again
    assert summary.added == 1 and list(s.tracker.issues) == ["ISS-0001"]


def test_report_order_inside_a_file_does_not_change_grouping(tmp_file):
    reports = [report(f"r{i}", trace=NAN if i % 3 else TIMEOUT) for i in range(12)]
    a, b = Session(), Session()
    a.load(tmp_file("".join(reports), "a.txt"))
    b.load(tmp_file("".join(reversed(reports)), "b.txt"))
    shape = lambda s: sorted((i.id, i.title, i.report_count) for i in s.tracker.issues.values())  # noqa: E731
    assert shape(a) == shape(b)
