"""Output and command-line behaviour: what a user sees after each file and per issue."""
import io
import subprocess
import sys
from pathlib import Path

from conftest import report
from crashcat import display
from crashcat.cli import Shell, main, split_args
from crashcat.session import Session

ROOT = Path(__file__).resolve().parent.parent

NAN = ("java.lang.IllegalArgumentException: Cannot round NaN value.\n"
       "\tat com.example.app.insights.MoodChart.drawAverage(MoodChart.kt:102)\n"
       "\tat com.example.app.insights.MoodChart.onDraw(MoodChart.kt:61)\n"
       "\tat android.view.View.draw(View.java:1)\n")
TIMEOUT = ("java.net.SocketTimeoutException: timeout\n"
           "\tat okio.SocketAsyncTimeout.newTimeoutException(JvmOkio.kt:146)\n"
           "\tat com.example.app.sync.SyncClient.push(SyncClient.kt:88)\n")


def run_shell(*lines: str, session: Session | None = None) -> str:
    out = io.StringIO()
    shell = Shell(session or Session(), color=False, stdout=out)
    for line in lines:
        shell.onecmd(line)
    return out.getvalue()


def two_weeks(tmp_file):
    w1 = tmp_file(report("r_1", trace=NAN) + report("r_2", trace=NAN, user="u_2")
                  + report("r_2", trace=NAN, user="u_2")           # exact duplicate
                  + "=== report r_bad ===\ntime: yesterday\n", "week1.txt")
    w2 = tmp_file(report("r_3", trace=TIMEOUT, crashed="no", release="4.2.0"), "week2.txt")
    return w1, w2


def test_load_prints_summary_and_ranked_list(tmp_file):
    w1, _ = two_weeks(tmp_file)
    out = run_shell(f"load {w1}")
    assert "reports added to issues: 2" in out
    assert "duplicates: 1" in out
    assert "invalid: 1" in out
    assert "ISS-0001" in out and "new" in out
    assert "IllegalArgumentException in MoodChart.drawAverage: Cannot round NaN value." in out


def test_statuses_and_quiet_last_after_second_file(tmp_file):
    w1, w2 = two_weeks(tmp_file)
    out = run_shell(f"load {w1} {w2}", "issues")
    listing = out.split("Issues after file #2")[-1]
    # The new caught timeout is ranked above the crash that went quiet.
    assert listing.index("ISS-0002") < listing.index("ISS-0001")
    assert "quiet" in listing


def test_show_contains_everything_about_an_issue(tmp_file):
    w1, w2 = two_weeks(tmp_file)
    out = run_shell(f"load {w1} {w2}", "show ISS-0001")
    detail = out.split("ISS-0001  IllegalArgumentException")[-1]
    for needle in ("status:", "quiet", "reports:", "2 total", "users:", "2 distinct", "first seen:",
                   "2026-11-02 09:23Z", "last seen:", "releases:", "4.1.0", "MoodChart.drawAverage(MoodChart.kt:102)"):
        assert needle in detail, needle


def test_show_accepts_bare_number_and_reports_unknown(tmp_file):
    w1, _ = two_weeks(tmp_file)
    out = run_shell(f"load {w1}", "show 1", "show ISS-9999")
    assert "ISS-0001  IllegalArgumentException" in out
    assert "No issue ISS-9999" in out


def test_reports_lists_every_report_once(tmp_file):
    w1, _ = two_weeks(tmp_file)
    out = run_shell(f"load {w1}", "reports ISS-0001")
    assert "2 reports" in out
    assert out.count("r_1 ") == 1 and out.count("r_2 ") == 1


def test_reload_is_refused_then_forced(tmp_file):
    w1, _ = two_weeks(tmp_file)
    out = run_shell(f"load {w1}", f"load {w1}", f"load {w1} --force")
    assert "Skipped" in out and "already loaded" in out
    assert "file #2" in out          # --force processes it as another week
    assert "duplicates: 3" in out    # ... where every valid report is already known


def test_reset_starts_ids_again(tmp_file):
    w1, w2 = two_weeks(tmp_file)
    s = Session()
    run_shell(f"load {w1}", "reset", f"load {w2}", session=s)
    assert list(s.tracker.issues) == ["ISS-0001"]
    assert "SocketTimeoutException" in s.tracker.issues["ISS-0001"].title


def test_missing_file_and_unknown_command_do_not_crash(tmp_file):
    out = run_shell("load does-not-exist.txt", "frobnicate", "issues")
    assert "Cannot read does-not-exist.txt" in out
    assert "Unknown command" in out
    assert "No files processed yet" in out or "no issues" in out.lower()


def test_split_args_handles_quotes_and_windows_paths():
    assert split_args(r'"C:\My Data\week 1.txt" w2.txt --force') == [r"C:\My Data\week 1.txt", "w2.txt", "--force"]


def test_one_shot_main(tmp_file, capsys):
    w1, w2 = two_weeks(tmp_file)
    assert main(["--no-color", "--no-db", "load", w1, w2]) == 0
    out = capsys.readouterr().out
    assert "file #1" in out and "file #2" in out


def test_state_continues_across_runs_and_fresh_starts_over(tmp_file, tmp_path, capsys):
    w1, w2 = two_weeks(tmp_file)
    db = str(tmp_path / "state.db")
    main(["--no-color", "--db", db, "load", w1])
    main(["--no-color", "--db", db, "load", w2])
    out = capsys.readouterr().out.split("Continuing from")[-1]
    assert "1 file(s) processed, 1 issues" in out
    assert "file #2" in out and "quiet" in out           # week 1's issue went quiet in run 2
    main(["--no-color", "--db", db, "--fresh", "load", w2])
    out = capsys.readouterr().out
    assert "Continuing" not in out and "file #1" in out


def test_module_entry_point(tmp_file, tmp_path):
    """`python -m crashcat load ...` works from a fresh process (state file in a temp dir)."""
    w1, _ = two_weeks(tmp_file)
    env = {"PYTHONPATH": str(ROOT / "src"), "NO_COLOR": "1", "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    proc = subprocess.run([sys.executable, "-m", "crashcat", "load", w1], capture_output=True, text=True,
                          env=env, timeout=60, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "ISS-0001" in proc.stdout
    assert (tmp_path / "crashcat.db").exists()


def test_releases_sorted_by_version():
    from collections import Counter
    assert display.releases_text(Counter({"4.10.0": 1, "4.2.0": 1, "4": 1, "4.9": 1})) == "4, 4.2.0, 4.9, 4.10.0"


def test_issues_status_filter_keeps_overall_rank(tmp_file):
    w1, w2 = two_weeks(tmp_file)
    out = run_shell(f"load {w1} {w2}", "issues --status quiet", "issues --status back", "issues --status nope")
    quiet = out.split("with status `quiet`")[1].split("Details")[0]
    assert "ISS-0001" in quiet and "ISS-0002" not in quiet
    assert "  2  ISS-0001" in quiet                    # still shows its overall rank (#2)
    back = out.split("with status `back`")[1].split("Details")[0]
    assert "(none)" in back
    assert "Usage: issues" in out


# ---------------------------------------------------------------- paths and bad input
def test_paths_with_spaces_and_unicode(tmp_path, capsys):
    folder = tmp_path / "crash reports" / "wëek ☃"
    folder.mkdir(parents=True)
    f = folder / "week 1.txt"
    f.write_text(report("r_1", trace=NAN), encoding="utf-8")
    out = run_shell(f'load "{f}"')                              # quoted in the shell
    assert "reports added to issues: 1" in out
    out = run_shell(f"load '{f}'")                              # single quotes too
    assert "reports added to issues: 1" in out
    assert main(["--no-db", "--no-color", "load", str(f)]) == 0  # a single argv element with spaces
    assert "reports added to issues: 1" in capsys.readouterr().out
    assert main(["--no-db", "--no-color", "-c", f'load "{f}"; files']) == 0
    assert "week 1.txt" in capsys.readouterr().out


def test_invalid_commands_and_arguments_give_usage_not_errors(tmp_file):
    w1, _ = two_weeks(tmp_file)
    out = run_shell("load", "show", "reports", "issues --top", "issues --top x", "issues --status maybe",
                    "show ISS-0001", f"load {w1}", "show nonsense", "reports ISS-0099", "!!!", "")
    assert out.count("Usage: load") == 1
    assert out.count("Which issue?") == 2
    assert out.count("Usage: issues") == 3
    assert "No issue ISS-0001" in out and "No issue nonsense" in out and "No issue ISS-0099" in out
    assert "Unknown command: !!!" in out


def test_missing_file_among_others_does_not_stop_the_rest(tmp_file):
    w1, w2 = two_weeks(tmp_file)
    out = run_shell(f"load {w1} missing-week.txt {w2}")
    assert "Cannot read missing-week.txt" in out
    assert "file #1" in out and "file #2" in out                # the missing file is not counted as a week


def test_directory_and_binary_file_are_handled(tmp_path, tmp_file):
    out = run_shell(f'load "{tmp_path}"')
    assert "Cannot read" in out
    binary = tmp_file(b"\x00\xff\xfe\x00" * 5000, "blob.bin")
    out = run_shell(f"load {binary}")
    assert "reports added to issues: 0" in out
