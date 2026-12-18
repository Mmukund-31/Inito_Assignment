"""Persistence: a restarted session must be indistinguishable from one that never stopped."""
import pytest

from conftest import data_file, report, requires_data
from crashcat.session import Session
from crashcat.store import SCHEMA_VERSION, Store, StoreError

NAN = ("java.lang.IllegalArgumentException: Cannot round NaN value.\n"
       "\tat com.example.app.insights.MoodChart.drawAverage(MoodChart.kt:102)\n"
       "\tat com.example.app.insights.MoodChart.onDraw(MoodChart.kt:61)\n")


def draft(cls: str, method: str) -> str:
    """The same bug before and after a class + method rename (needs the fuzzy matcher, rule R1)."""
    return ("java.lang.IllegalStateException: Draft 0a1b2c3d-0000-1111-2222-333344445555 already committed\n"
            f"\tat com.example.app.editor.{cls}.{method}({cls}.kt:40)\n"
            "\tat com.example.app.editor.EditorViewModel$onTextChanged$1.invokeSuspend(EditorViewModel.kt:70)\n"
            "\tat android.os.Looper.loop(Looper.java:289)\n")


TIMEOUT = ("java.net.SocketTimeoutException: timeout\n"
           "\tat okio.SocketAsyncTimeout.newTimeoutException(JvmOkio.kt:146)\n"
           "\tat com.example.app.sync.SyncClient.push(SyncClient.kt:88)\n")


def snapshot(s: Session) -> dict:
    issues = {}
    for i in s.tracker.issues.values():
        issues[i.id] = (i.title, i.fatal, i.example_trace, i.example_report_id, tuple(i.signatures),
                        i.status(s.current), i.report_count, frozenset(i.users), dict(i.releases),
                        i.first_seen, i.last_seen, dict(i.file_reports),
                        {k: frozenset(v) for k, v in i.file_users.items()}, tuple(i.reports))
    return {"issues": issues, "files": list(s.files), "seen": set(s.seen_ids),
            "prefixes": s.app_prefixes, "current": s.current}


def weeks(tmp_file):
    return [
        tmp_file(report("r_1", trace=NAN) + report("r_2", trace=NAN, user=None)
                 + report("r_d1", trace=draft("DraftStore", "autosave"), crashed="no")
                 + report("r_2", trace=NAN) + "=== report ===\n", "w1.txt"),
        tmp_file(report("r_3", trace=TIMEOUT, crashed="no", release="4.2.0")
                 + report("r_4", trace=draft("DraftRepository", "persistDraft"), crashed="no",
                          release="4.2.0", user="u_9"), "w2.txt"),
        tmp_file(report("r_5", trace=NAN, time="2026-11-20T08:00:00+05:30"), "w3.txt"),
    ]


def test_restart_between_every_file_equals_one_long_run(tmp_file, tmp_path):
    files = weeks(tmp_file)
    straight = Session()
    for f in files:
        straight.load(f)

    db = str(tmp_path / "state.db")
    for f in files:                      # a new process for every file
        store = Store(db)
        Session(store=store).load(f)
        store.close()
    store = Store(db)
    restored = Session(store=store)
    assert snapshot(restored) == snapshot(straight)
    store.close()


def test_restored_session_matches_the_next_file_the_same_way(tmp_file, tmp_path):
    """The fuzzy matcher's state (aliases, features, name statistics) survives a restart."""
    w1, w2, w3 = weeks(tmp_file)
    straight = Session()
    for f in (w1, w2, w3):
        straight.load(f)
    db = str(tmp_path / "s.db")
    first = Session(store=Store(db))
    first.load(w1)
    first.store.close()
    second = Session(store=Store(db))
    s2 = second.load(w2)
    draft_issue = next(i.id for i in second.tracker.issues.values() if "DraftStore" in i.title)
    assert [m[0] for m in s2.fuzzy_matches] == [draft_issue]      # rename matched after restart
    second.load(w3)
    assert snapshot(second) == snapshot(straight)
    second.store.close()


def test_reimport_refused_after_restart(tmp_file, tmp_path):
    w1 = weeks(tmp_file)[0]
    db = str(tmp_path / "s.db")
    a = Session(store=Store(db))
    a.load(w1)
    a.store.close()
    b = Session(store=Store(db))
    assert b.load(w1).skipped
    b.store.close()


def test_duplicates_detected_across_restart(tmp_file, tmp_path):
    db = str(tmp_path / "s.db")
    a = Session(store=Store(db))
    a.load(tmp_file(report("r_1", trace=NAN), "a.txt"))
    a.store.close()
    b = Session(store=Store(db))
    summary = b.load(tmp_file(report("r_1", trace=NAN) + report("r_7", trace=NAN), "b.txt"))
    assert (summary.added, summary.duplicates) == (1, 1)
    b.store.close()


def test_reset_clears_the_database(tmp_file, tmp_path):
    db = str(tmp_path / "s.db")
    w1, w2, _ = weeks(tmp_file)
    a = Session(store=Store(db))
    a.load(w1)
    a.reset()
    a.load(w2)
    a.store.close()
    b = Session(store=Store(db))
    assert b.files == [("w2.txt", b.files[0][1])]
    assert list(b.tracker.issues) == ["ISS-0001", "ISS-0002"]
    assert "r_1" not in b.seen_ids
    b.store.close()


def test_empty_file_is_a_persisted_week(tmp_file, tmp_path):
    db = str(tmp_path / "s.db")
    w1 = weeks(tmp_file)[0]
    a = Session(store=Store(db))
    a.load(w1)
    a.load(tmp_file("", "empty.txt"))
    a.store.close()
    b = Session(store=Store(db))
    assert b.current == 1
    assert b.tracker.issues["ISS-0001"].status(b.current) == "quiet"
    b.store.close()


def test_incompatible_schema_is_refused(tmp_path):
    db = str(tmp_path / "s.db")
    s = Store(db)
    s.db.execute("UPDATE meta SET value = 'old' WHERE key = 'schema_version'")
    s.db.commit()
    s.close()
    with pytest.raises(StoreError):
        Store(db)
    assert SCHEMA_VERSION != "old"


@requires_data
def test_real_weeks_restart_equivalence(tmp_path):
    files = [str(data_file(f"reports-week{n}.txt")) for n in range(1, 5)]
    straight = Session()
    for f in files:
        straight.load(f)
    db = str(tmp_path / "real.db")
    for f in files:
        store = Store(db)
        Session(store=store).load(f)
        store.close()
    store = Store(db)
    assert snapshot(Session(store=store)) == snapshot(straight)
    store.close()
