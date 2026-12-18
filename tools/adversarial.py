"""Adversarial grouping scenarios with known expected assignments.

Each scenario is a short sequence of weekly files built from hand-written traces. Each report carries
the label of the issue it truly belongs to. A scenario is processed exactly as the CLI would, file by
file through a Session, and then scored:

* false merges = for each predicted issue, (number of distinct true issues in it) - 1
* false splits = for each true issue, (number of predicted issues it is spread over) - 1

Scenarios marked `limitation` are cases where the conservative design is expected to get it wrong.
They are kept, so a change in behaviour is noticed (tests/test_adversarial.py pins every outcome).

    python tools/adversarial.py          # prints the table used in EXPERIMENTS.md
"""
from __future__ import annotations

import os
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from crashcat.session import Session  # noqa: E402

PKG = "com.acme.notes"
FULL_ROOTS = ("android", "java", "okhttp3", "okio", "kotlin", "io", "net", "org")   # already fully qualified
BOTTOM = ["android.os.Handler.dispatchMessage", "android.os.Looper.loop", "android.app.ActivityThread.main"]


def trace(header: str, frames: list[str], variant: int = 0, causes: list[tuple[str, list[str]]] = ()) -> str:
    """Render a JVM trace. Frames without a package get the app package. `variant` shifts line numbers
    and lambda numbers, as a new build would."""
    def at(symbol: str, k: int) -> str:
        full = symbol if symbol.split(".")[0] in FULL_ROOTS else f"{PKG}.{symbol}"
        cls = full.rsplit(".", 1)[0].split("$")[0].rsplit(".", 1)[-1]
        return f"\tat {full.replace('$N', f'${variant + 1}')}({cls}.kt:{20 + 7 * k + 3 * variant})"
    lines = [header] + [at(f, k) for k, f in enumerate(frames + BOTTOM)]
    for cause_header, cause_frames in causes:
        lines.append(f"Caused by: {cause_header}")
        lines += [at(f, k) for k, f in enumerate(cause_frames)]
        lines.append(f"\t... {len(BOTTOM)} more")
    return "\n".join(lines)


@dataclass
class Scenario:
    name: str
    expected: str                                   # what should happen, in words
    weeks: list[list[tuple]]                        # per file: (true issue label, trace, crashed[, count])
    limitation: bool = False                        # documented case the design gets wrong on purpose
    reports_per_label: int = 3


def _r(label: str, header: str, frames: list[str], crashed: bool = True, n: int | None = None, **kw) -> list[tuple]:
    """One report template; `n` copies (default: the scenario's reports_per_label)."""
    return [(label, trace(header, frames, **kw), crashed, n)]


def _background(n_issues: int, per_issue: int) -> list[tuple]:
    """Ordinary crashes of the main app, to set how much of the data a module or library covers."""
    return [x for i in range(n_issues)
            for x in _r(f"bg{i}", f"java.lang.IllegalStateException: background {chr(97 + i)}",
                        [f"screen{i}.Screen{i}Presenter.render", f"screen{i}.Screen{i}Fragment.onStart"], n=per_issue)]


def _second_root(share: float) -> Scenario:
    """Two bugs inside a module published under a different package root, called from the same app class."""
    per = max(1, round(share * 100 / 2))
    return Scenario(f"module with its own package root ({share:.0%} of reports)",
                    "two issues: Uploader.push and Downloader.pull are different code in io.notekit",
                    [_background(5, 20)
                     + _r("A", "java.io.IOException", ["io.notekit.sync.Uploader.push", "sync.SyncWorker.doWork"], crashed=False, n=per)
                     + _r("B", "java.io.IOException", ["io.notekit.sync.Downloader.pull", "sync.SyncWorker.doWork"], crashed=False, n=per)])


def _unknown_library(share: float) -> Scenario:
    """A third-party library not on the list throws the same error for two different app features."""
    per = max(1, round(share * 100 / 2))
    return Scenario(f"unlisted library throws for two features ({share:.0%} of reports)",
                    "two issues: sync push and feed load fail inside the same library call",
                    [_background(5, 20)
                     + _r("A", "java.net.SocketTimeoutException: timeout", ["net.fastwire.http.Engine.call", "net.fastwire.http.Engine.execute", "sync.SyncApi.push"], crashed=False, n=per)
                     + _r("B", "java.net.SocketTimeoutException: timeout", ["net.fastwire.http.Engine.call", "net.fastwire.http.Engine.execute", "feed.FeedApi.load"], crashed=False, n=per)])


NPE = "java.lang.NullPointerException"
ISE = "java.lang.IllegalStateException"
IAE = "java.lang.IllegalArgumentException"

SCENARIOS: list[Scenario] = [
    Scenario("same helper, different messages",
             "two issues: same throw site, different failure text",
             [_r("A", f"{ISE}: Expected BEGIN_OBJECT but was STRING", ["data.JsonReader.readObject", "feed.FeedRepository.parse"])
              + _r("B", f"{ISE}: Unterminated string at line 4", ["data.JsonReader.readObject", "sync.SyncRepository.parse"])]),
    Scenario("same helper, same message, different callers",
             "two issues (two callers misuse one helper the same way)",
             [_r("A", f"{ISE}: Cache is closed", ["data.DiskCache.load", "feed.FeedViewModel.refresh"])
              + _r("B", f"{ISE}: Cache is closed", ["data.DiskCache.load", "settings.SettingsViewModel.restore"])],
             limitation=True),
    Scenario("accessor helper, different callers",
             "two issues: the helper only delegates, the caller is the bug",
             [_r("A", "kotlin.UninitializedPropertyAccessException: lateinit property binding has not been initialized",
                 ["ui.BaseFragment.getBinding", "ui.ProfileFragment.onDestroyView"])
              + _r("B", "kotlin.UninitializedPropertyAccessException: lateinit property binding has not been initialized",
                   ["ui.BaseFragment.getBinding", "ui.SearchFragment.onResume"])]),
    Scenario("similar class names, different code, same week",
             "two issues: ProfileLoader.load and ProfileSaver.save are different code",
             [_r("A", NPE, ["profile.ProfileLoader.load", "profile.ProfileViewModel.open"])
              + _r("B", NPE, ["profile.ProfileSaver.save", "profile.ProfileViewModel.open"])]),
    Scenario("similar class names, different code, next week",
             "two issues: ProfileSaver appears in week 2 while ProfileLoader still occurs",
             [_r("A", NPE, ["profile.ProfileLoader.load", "profile.ProfileViewModel.open"]),
              _r("A", NPE, ["profile.ProfileLoader.load", "profile.ProfileViewModel.open"], variant=1)
              + _r("B", NPE, ["profile.ProfileSaver.save", "profile.ProfileViewModel.open"])]),
    Scenario("rename, caller unchanged",
             "one issue: DraftStore.autosave became DraftRepository.persistDraft",
             [_r("A", f"{ISE}: Draft 9d1c already committed", ["editor.DraftStore.autosave", "editor.EditorViewModel$N.invokeSuspend"], crashed=False),
              _r("A", f"{ISE}: Draft 77af already committed", ["editor.DraftRepository.persistDraft", "editor.EditorViewModel$N.invokeSuspend"], crashed=False, variant=1)]),
    Scenario("rename, caller also renamed",
             "one issue: class, method and caller all renamed in one release",
             [_r("A", f"{ISE}: Draft 9d1c already committed", ["editor.DraftStore.autosave", "editor.EditorViewModel.onText"], crashed=False),
              _r("A", f"{ISE}: Draft 77af already committed", ["editor.DraftRepository.persistDraft", "editor.EditorPresenter.onText"], crashed=False, variant=1)],
             limitation=True),
    Scenario("type and message change, same app path",
             "one issue: `!!` became requireNotNull (NPE -> IAE) in the same code",
             [_r("A", NPE, ["sync.SyncWorker.mergeRemote", "sync.SyncWorker.doWork"], crashed=False),
              _r("A", f"{IAE}: Required value was null.", ["sync.SyncWorker.mergeRemote", "sync.SyncWorker.doWork"], crashed=False, variant=1)]),
    Scenario("type and message change, different path",
             "two issues: new exception elsewhere in week 2",
             [_r("A", NPE, ["sync.SyncWorker.mergeRemote", "sync.SyncWorker.doWork"]),
              _r("A", NPE, ["sync.SyncWorker.mergeRemote", "sync.SyncWorker.doWork"], variant=1)
              + _r("B", f"{IAE}: Invalid page size", ["feed.FeedPager.load", "feed.FeedViewModel.next"])]),
    Scenario("library exception vs app exception, same app frame",
             "two issues: network timeout inside okhttp vs the app's own HTTP error",
             [_r("A", "java.net.SocketTimeoutException: timeout", ["okhttp3.internal.connection.RealCall.execute", "net.ApiClient.execute", "sync.SyncApi.push"], crashed=False)
              + _r("B", "com.acme.notes.net.ApiException: HTTP 500 for POST /v2/notes", ["net.ApiClient.execute", "sync.SyncApi.push"], crashed=False)]),
    Scenario("library exception type change, same app frame",
             "two issues: timeout vs DNS failure are different problems",
             [_r("A", "java.net.SocketTimeoutException: timeout", ["okhttp3.internal.connection.RealCall.execute", "net.ApiClient.execute", "sync.SyncApi.push"], crashed=False),
              _r("A", "java.net.SocketTimeoutException: timeout", ["okhttp3.internal.connection.RealCall.execute", "net.ApiClient.execute", "sync.SyncApi.push"], crashed=False, variant=1)
              + _r("B", "java.net.UnknownHostException: Unable to resolve host \"api.acme.com\"", ["okhttp3.internal.connection.RealCall.execute", "net.ApiClient.execute", "sync.SyncApi.push"], crashed=False)]),
    Scenario("two equally plausible candidates",
             "three issues: a new class resembles two existing issues equally, so the margin refuses to pick",
             [_r("A", f"{ISE}: closed", ["editor.DraftCacheWriter.write", "editor.EditorViewModel.save"])
              + _r("B", f"{ISE}: closed", ["editor.DraftQueueWriter.write", "editor.EditorViewModel.save"]),
              _r("C", f"{ISE}: closed", ["editor.DraftFileWriter.write", "editor.EditorViewModel.save"])]),
    Scenario("same crash newly wrapped",
             "one issue: release 2 wraps the same NPE in a RuntimeException",
             [_r("A", f"{NPE}: Attempt to invoke virtual method 'int Entry.getId()' on a null object reference", ["feed.FeedAdapter.bindEntry", "feed.FeedAdapter.onBind"]),
              _r("A", "java.lang.RuntimeException: Unable to bind view", ["feed.FeedFragment.render"], variant=1,
                 causes=[(f"{NPE}: Attempt to invoke virtual method 'int Entry.getId()' on a null object reference", ["feed.FeedAdapter.bindEntry", "feed.FeedAdapter.onBind", "feed.FeedFragment.render"])])]),
    Scenario("new build: line numbers, lambdas, package move",
             "one issue",
             [_r("A", f"{IAE}: Cannot round NaN value.", ["insights.MoodChart.drawAverage", "insights.MoodChart$N.invoke"]),
              _r("A", f"{IAE}: Cannot round NaN value.", ["stats.MoodChart.drawAverage", "stats.MoodChart$N.invoke"], variant=2)]),
    Scenario("variable value in message (enum, id, path)",
             "one issue per throw site regardless of the value",
             [_r("A", f"{IAE}: Unknown entry type: VOICE", ["model.EntryType.fromString", "data.EntryMapper.map"])
              + _r("A", f"{IAE}: Unknown entry type: VIDEO", ["model.EntryType.fromString", "data.EntryMapper.map"], variant=1)
              + _r("B", "java.io.FileNotFoundException: /data/user/0/com.acme.notes/files/a1.jpg: open failed: ENOENT", ["files.AttachmentStore.open", "files.AttachmentViewer.show"], crashed=False)
              + _r("B", "java.io.FileNotFoundException: /data/user/10/com.acme.notes/files/zz-9.png: open failed: ENOENT", ["files.AttachmentStore.open", "files.AttachmentViewer.show"], crashed=False, variant=1)]),
    Scenario("same throw site, crash vs caught",
             "two issues: a handled error and a crash need different fixes",
             [_r("A", f"{ISE}: Not connected", ["sync.SyncClient.push", "sync.SyncWorker.doWork"], crashed=True)
              + _r("B", f"{ISE}: Not connected", ["sync.SyncClient.push", "sync.SyncWorker.doWork"], crashed=False)]),
] + [_second_root(s) for s in (0.4, 0.1)] + [_unknown_library(s) for s in (0.4, 0.1)]


@dataclass
class Result:
    scenario: Scenario
    true_issues: int
    predicted_issues: int
    false_merges: int
    false_splits: int
    assignment: dict[str, set[str]] = field(default_factory=dict)   # true label -> predicted issue ids

    @property
    def correct(self) -> bool:
        return self.false_merges == 0 and self.false_splits == 0


def run(scenario: Scenario) -> Result:
    session = Session()
    truth: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        n = 0
        for w, week in enumerate(scenario.weeks):
            blocks = []
            for label, text, crashed, count in week:
                for k in range(count or scenario.reports_per_label):
                    n += 1
                    rid = f"adv_{n}"
                    truth[rid] = label
                    blocks.append(f"=== report {rid} ===\ntime: 2026-12-0{w + 1}T1{k % 10}:{k // 10 % 60:02d}:00Z\nrelease: 1.{w}.0\n"
                                  f"user: u_{label}_{k}\ndevice: Pixel 8\ncrashed: {'yes' if crashed else 'no'}\n\n{text}\n")
            path = os.path.join(tmp, f"week{w + 1}.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(blocks))
            session.load(path)
    predicted = {ref.id: issue.id for issue in session.tracker.issues.values() for ref in issue.reports}
    by_true: dict[str, set[str]] = defaultdict(set)
    by_pred: dict[str, set[str]] = defaultdict(set)
    for rid, label in truth.items():
        by_true[label].add(predicted[rid])
        by_pred[predicted[rid]].add(label)
    return Result(scenario, len(by_true), len(by_pred),
                  false_merges=sum(len(v) - 1 for v in by_pred.values()),
                  false_splits=sum(len(v) - 1 for v in by_true.values()),
                  assignment=dict(by_true))


def run_all() -> list[Result]:
    return [run(s) for s in SCENARIOS]


def main() -> None:
    results = run_all()
    print("| Scenario | Expected grouping | true issues | predicted issues | false merges | false splits | result |")
    print("|---|---|---|---|---|---|---|")
    for r in results:
        verdict = "correct" if r.correct else ("known limitation" if r.scenario.limitation else "**wrong**")
        print(f"| {r.scenario.name} | {r.scenario.expected} | {r.true_issues} | {r.predicted_issues} | "
              f"{r.false_merges} | {r.false_splits} | {verdict} |")
    print(f"\n{sum(r.correct for r in results)}/{len(results)} correct; "
          f"false merges {sum(r.false_merges for r in results)}, false splits {sum(r.false_splits for r in results)}")


if __name__ == "__main__":
    main()
