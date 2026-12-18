"""Cross-release identity: renamed/moved code, changed exception type, variant messages."""
from crashcat.matcher import templates_close
from crashcat.session import Session
from conftest import report

T = "\tat "
FRAMEWORK_BOTTOM = f"{T}android.os.Looper.loop(Looper.java:289)\n{T}android.app.ActivityThread.main(ActivityThread.java:8162)"


def load_weeks(tmp_file, *weeks):
    """Each week is a list of (report_id, trace, crashed); week n ships release 4.n.0 (a code change
    arrives with a new release). Returns the session and issue per report."""
    s = Session()
    for n, week in enumerate(weeks):
        text = "".join(report(rid=rid, trace=trace, crashed=crashed, user=f"u_{rid}", release=f"4.{n}.0")
                       for rid, trace, crashed in week)
        s.load(tmp_file(text, f"w{n}.txt"))
    issue_of = {ref.id: issue.id for issue in s.tracker.issues.values() for ref in issue.reports}
    return s, issue_of


def draft(cls, method, lam):
    return (f"java.lang.IllegalStateException: Draft 0a1b2c3d-0000-1111-2222-33334444{lam}555 already committed\n"
            f"{T}com.acme.editor.{cls}.{method}({cls}.kt:4{lam})\n"
            f"{T}com.acme.editor.EditorViewModel$onTextChanged${lam}.invokeSuspend(EditorViewModel.kt:7{lam})\n{FRAMEWORK_BOTTOM}")


def test_renamed_class_and_method_find_existing_issue(tmp_file):
    _, issue = load_weeks(tmp_file, [("r1", draft("DraftStore", "autosave", 1), "no")],
                          [("r2", draft("DraftRepository", "persistDraft", 2), "no")])
    assert issue["r1"] == issue["r2"]


def test_rename_without_shared_caller_is_not_merged(tmp_file):
    other = draft("DraftRepository", "persistDraft", 2).replace("EditorViewModel$onTextChanged$2", "SyncWorker")
    _, issue = load_weeks(tmp_file, [("r1", draft("DraftStore", "autosave", 1), "no")], [("r2", other, "no")])
    assert issue["r1"] != issue["r2"]


def test_unrelated_class_with_same_caller_is_not_merged(tmp_file):
    _, issue = load_weeks(tmp_file, [("r1", draft("DraftStore", "autosave", 1), "no")],
                          [("r2", draft("PaymentGateway", "charge", 1), "no")])
    assert issue["r1"] != issue["r2"]


def npe_or_iae(exc):
    return (f"{exc}\n{T}com.acme.sync.SyncWorker.mergeRemote(SyncWorker.kt:127)\n"
            f"{T}com.acme.sync.SyncWorker.doWork(SyncWorker.kt:41)\n{FRAMEWORK_BOTTOM}")


def test_exception_type_change_on_identical_app_path(tmp_file):
    _, issue = load_weeks(tmp_file, [("r1", npe_or_iae("java.lang.NullPointerException"), "no")],
                          [("r2", npe_or_iae("java.lang.IllegalArgumentException: Required value was null."), "no")])
    assert issue["r1"] == issue["r2"]


def test_library_thrown_type_change_is_a_different_issue(tmp_file):
    def net(exc):
        return (f"{exc}\n{T}okhttp3.internal.connection.RealCall.execute(RealCall.kt:149)\n"
                f"{T}com.acme.net.ApiClient.execute(ApiClient.kt:55)\n{T}com.acme.sync.SyncApi.push(SyncApi.kt:66)")
    _, issue = load_weeks(tmp_file, [("r1", net("java.net.SocketTimeoutException: timeout"), "no"),
                                     ("r2", net("java.net.UnknownHostException: Unable to resolve host"), "no")])
    assert issue["r1"] != issue["r2"]


def test_crash_and_caught_error_never_merge(tmp_file):
    _, issue = load_weeks(tmp_file, [("r1", npe_or_iae("java.lang.NullPointerException"), "no")],
                          [("r2", npe_or_iae("java.lang.NullPointerException"), "yes")])
    assert issue["r1"] != issue["r2"]


def test_accessor_callers_stay_apart_even_with_fuzzy_rules(tmp_file):
    def t(caller):
        return ("kotlin.UninitializedPropertyAccessException: lateinit property binding has not been initialized\n"
                f"{T}com.acme.ui.BaseFragment.getBinding(BaseFragment.kt:20)\n{T}com.acme.{caller}(X.kt:9)\n{FRAMEWORK_BOTTOM}")
    _, issue = load_weeks(tmp_file, [("r1", t("profile.ProfileFragment.onDestroyView"), "yes"),
                                     ("r2", t("search.SearchFragment.onResume"), "yes")])
    assert issue["r1"] != issue["r2"]


def test_extract_method_refactor_keeps_issue(tmp_file):
    base = (f"java.lang.NullPointerException: Attempt to invoke virtual method 'java.lang.String com.acme.Author.getName()' on a null object reference\n"
            "{extra}" f"{T}com.acme.feed.FeedAdapter.bindEntry(FeedAdapter.kt:88)\n{T}com.acme.feed.FeedAdapter.onBindViewHolder(FeedAdapter.kt:61)\n{FRAMEWORK_BOTTOM}")
    _, issue = load_weeks(tmp_file, [("r1", base.format(extra=""), "yes")],
                          [("r2", base.format(extra=f"{T}com.acme.feed.FeedAdapter.bindAuthor(FeedAdapter.kt:120)\n"), "yes")])
    assert issue["r1"] == issue["r2"]


def test_variant_message_words_on_identical_path(tmp_file):
    def t(mood):
        return (f"java.lang.IllegalStateException: Unknown mood: {mood}\n{T}com.acme.mood.MoodParser.parse(MoodParser.kt:3)\n"
                f"{T}com.acme.mood.MoodRepository.load(MoodRepository.kt:9)")
    _, issue = load_weeks(tmp_file, [("r1", t("happy"), "yes"), ("r2", t("sad"), "yes")])
    assert issue["r1"] == issue["r2"]


def test_templates_close():
    assert templates_close("Unknown mood: happy", "Unknown mood: sad")
    assert not templates_close("<c> <n> for <c> <url api.x/<n>/me>", "<c> <n> for <c> <url api.x/<n>/entries>")
    assert not templates_close("Socket closed", "Connection reset by peer")
    assert not templates_close("a b c d", "a x y d")


def test_blocking_compares_only_issues_some_rule_could_match():
    """1,000 issues thrown from one shared class: a new signature is compared with the few issues that
    share a rule key with it, not with the whole class (this was quadratic before; EXPERIMENTS Phase 11)."""
    from crashcat.fingerprint import Features
    from crashcat.matcher import Matcher

    def f(i, msg="check failed"):
        return Features(fatal=True, root_type=f"com.hot.Rule{i}Exception", template=msg, units=("Utils", f"Caller{i}"),
                        frames=(("Utils", "verify"), (f"Caller{i}", "run")), has_app_frames=True, app_thrown=True)
    m = Matcher()
    for i in range(1000):
        m.add(f"ISS-{i:04d}", f"sig{i}", f(i))
    assert m.candidates(f(7, "rule broken")) == {"ISS-0007"}
    assert m.candidates(f(5000)) == set()
