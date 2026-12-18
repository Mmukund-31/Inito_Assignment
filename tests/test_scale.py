"""Streaming/memory behaviour behind the scale numbers in EXPERIMENTS.md (Phase 8)."""
from conftest import data_file, report, requires_data
from crashcat.model import Report
from crashcat.parser import parse_text
from crashcat.session import Grouper, Session
from crashcat.tracker import ReportRef


def valid_reports(text: str) -> list[Report]:
    return [pb.report for pb in parse_text(text) if pb.is_valid]


def test_grouper_keeps_one_full_report_per_signature():
    reports = valid_reports("".join(report(f"r_{i}", user=f"u_{i % 7}") for i in range(200)))
    g = Grouper(0, None)
    for r in reports:
        g.add(r)
    groups = g.finish()
    assert len(groups) == 1
    assert isinstance(groups[0].example, Report)
    assert len(groups[0].reports) == 200 and all(type(x) is ReportRef for x in groups[0].reports)
    # repeated strings are shared, not copied per report
    users = {id(x.user) for x in groups[0].reports}
    assert len(users) == 7


def test_small_prefix_sample_gives_same_grouping(monkeypatch, tmp_file):
    """Prefix inference from a bounded sample must not change results when the sample is representative."""
    text = "".join(report(f"r_{i}", user=f"u_{i}") for i in range(50))
    path = tmp_file(text)
    a = Session()
    a.load(path)
    monkeypatch.setattr(Grouper, "PREFIX_SAMPLE", 5)
    b = Session()
    b.load(path)
    assert a.app_prefixes == b.app_prefixes
    assert [(i.id, i.report_count) for i in a.tracker.issues.values()] == \
           [(i.id, i.report_count) for i in b.tracker.issues.values()]


def test_file_without_app_frames_does_not_freeze_prefixes(tmp_file):
    platform_only = ("java.lang.IllegalStateException: boom\n"
                     "\tat android.os.Handler.dispatchMessage(Handler.java:1)\n"
                     "\tat android.os.Looper.loop(Looper.java:2)\n")
    s = Session()
    s.load(tmp_file(report("r_1", trace=platform_only), "a.txt"))
    assert s.app_prefixes is None                 # nothing to learn yet
    s.load(tmp_file(report("r_2"), "b.txt"))
    assert s.app_prefixes == ("com.example.",)


@requires_data
def test_real_week_with_tiny_prefix_sample(monkeypatch):
    """Even a 200-report sample learns the same prefixes on the real data."""
    full = Session()
    full.load(str(data_file("reports-week1.txt")))
    monkeypatch.setattr(Grouper, "PREFIX_SAMPLE", 200)
    small = Session()
    small.load(str(data_file("reports-week1.txt")))
    assert small.app_prefixes == full.app_prefixes
    assert len(small.tracker.issues) == len(full.tracker.issues)
