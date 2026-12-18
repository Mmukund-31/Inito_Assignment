from conftest import report
from crashcat.ranking import importance, rank
from crashcat.session import Session

T = "\tat "


def trace(cls):
    return f"java.lang.IllegalStateException: boom\n{T}com.acme.{cls}.run({cls}.kt:1)\n{T}android.os.Looper.loop(Looper.java:1)"


def load(tmp_file, *weeks):
    s = Session()
    for n, w in enumerate(weeks):
        s.load(tmp_file("".join(w), f"w{n}.txt"))
    return s, [i.title.split(" in ")[1].split(".")[0] for i in rank(list(s.tracker.issues.values()), s.current)]


def reports(cls, users, per_user=1, crashed="yes", prefix=None):
    prefix = prefix or cls
    return [report(f"{prefix}_{u}_{k}", user=f"u{u}", crashed=crashed, trace=trace(cls))
            for u in range(users) for k in range(per_user)]


def test_users_beat_report_volume(tmp_file):
    """A crash loop on 2 devices (200 reports) ranks below a crash hitting 10 people once each."""
    _, order = load(tmp_file, reports("Loop", users=2, per_user=100) + reports("Wide", users=10))
    assert order == ["Wide", "Loop"]


def test_crash_weighs_twice_a_caught_error(tmp_file):
    _, order = load(tmp_file, reports("Caught", users=15, crashed="no") + reports("Crash", users=10))
    assert order == ["Crash", "Caught"]                     # 15 x 0.5 = 7.5 < 10
    _, order = load(tmp_file, reports("Caught", users=30, crashed="no") + reports("Crash", users=10))
    assert order == ["Caught", "Crash"]                     # 30 x 0.5 = 15 > 10


def test_current_week_beats_all_time(tmp_file):
    """Old issue: 50 users last week, 3 now. New issue: 8 users now. 'Right now' wins."""
    _, order = load(tmp_file, reports("Old", users=50),
                    reports("Old", users=3, prefix="Old2") + reports("New", users=8))
    assert order == ["New", "Old"]


def test_quiet_issues_last_and_ordered_by_total_users(tmp_file):
    _, order = load(tmp_file, reports("BigOld", users=40) + reports("SmallOld", users=5),
                    reports("Tiny", users=1))
    assert order == ["Tiny", "BigOld", "SmallOld"]


def test_reports_without_users_do_not_count_as_people(tmp_file):
    anonymous = [report(f"a{k}", user=None, trace=trace("Anon")) for k in range(20)]
    s, order = load(tmp_file, anonymous + reports("Named", users=2))
    assert order == ["Named", "Anon"]
    anon = next(i for i in s.tracker.issues.values() if "Anon" in i.title)
    assert anon.report_count == 20 and importance(anon, s.current) == 0


def test_ties_broken_by_current_reports(tmp_file):
    _, order = load(tmp_file, reports("Few", users=3) + reports("Many", users=3, per_user=4))
    assert order == ["Many", "Few"]
