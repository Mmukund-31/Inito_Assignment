"""Synthetic crash-report generator for apps other than the sample app, with ground truth.

Purpose: measure how the grouping generalises to unseen apps (different packages, class names,
exceptions, message formats) and to release changes (renames, moves, new exception types), and
make sure messy input never breaks the program. Nothing here is used by the app itself.

Usage:  python tools/synth.py OUT_DIR [--seed 7] [--reports-per-week 1500] [--weeks 4]
Writes OUT_DIR/week1.txt ... weekN.txt and OUT_DIR/truth.tsv (report_id, issue_key, pattern, evolution).

Issue patterns (what the labelled sample showed, plus one adversarial case):
  plain           one throw site, one call path
  multi_site      several throw sites in the same class (one issue)            ~ issue-29
  multi_caller    same bug reached from different callers (one issue)           ~ issue-14/37
  accessor_pair   shared accessor in a Base class, two callers (TWO issues)     ~ issue-09/10
  helper_pair     shared helper, two callers, different message or fatality     ~ issue-17/35, 20/34
  hard_pair       shared helper, two callers, same message and fatality (TWO issues; adversarial)
  framework_only  no app frame anywhere                                         ~ issue-25/28
  deep_cause      root cause has only platform frames, app frames in the wrapper (`... N more`) ~ issue-31
Release evolution applied to some issues from a given release on:
  rename_class, rename_method, move_package, lambda_shift, extract_method, type_change, wrap
"""
from __future__ import annotations

import argparse
import os
import random
import uuid as uuidlib
from dataclasses import dataclass, field

NOUNS = ["Invoice", "Cart", "Playlist", "Workout", "Habit", "Budget", "Ticket", "Route", "Recipe", "Photo",
         "Message", "Contact", "Booking", "Coupon", "Review", "Lesson", "Episode", "Wallet", "Order", "Story",
         "Album", "Garden", "Shift", "Patient", "Parcel", "Flight", "Note", "Quiz", "Badge", "Device"]
ROLES = ["Repository", "Store", "Manager", "Adapter", "ViewModel", "Fragment", "Activity", "Worker", "Service",
         "Helper", "Parser", "Renderer", "Controller", "Client", "Mapper", "Validator", "Scheduler", "Loader",
         "Presenter", "Formatter"]
RENAMED_ROLE = {"Store": "Repository", "Manager": "Coordinator", "Helper": "Utils", "Parser": "Decoder",
                "Loader": "Fetcher", "Client": "Gateway", "Controller": "Handler", "Mapper": "Converter",
                "Repository": "DataSource", "Worker": "Job", "Validator": "Checker", "Renderer": "Painter",
                "Formatter": "Printer", "Scheduler": "Planner", "Presenter": "ViewModel", "Service": "Daemon",
                "Adapter": "Binder", "ViewModel": "StateHolder", "Fragment": "Screen", "Activity": "Host"}
VERBS = ["load", "save", "bind", "render", "parse", "apply", "fetch", "push", "update", "insert", "compute",
         "format", "validate", "schedule", "show", "open", "refresh", "merge", "resolve", "decode", "sync"]
RENAMED_VERB = {"load": "read", "save": "persist", "bind": "attach", "render": "draw", "parse": "decode",
                "apply": "commit", "fetch": "download", "push": "upload", "update": "patch", "insert": "add",
                "compute": "calculate", "format": "print", "validate": "check", "schedule": "enqueue",
                "show": "display", "open": "launch", "refresh": "reload", "merge": "combine", "resolve": "lookup",
                "decode": "unpack", "sync": "reconcile"}
CAPS = ["VIDEO", "AUDIO", "DRAFT", "ARCHIVED", "PREMIUM", "LEGACY", "CHECKLIST", "SHARED"]
WORDS = ["amount", "title", "currency", "avatar", "duration", "label", "color", "token", "status", "owner"]
MOODS = ["happy", "sad", "calm", "tired", "angry", "bored", "proud"]
DEVICES = ["Pixel 7 (Android 14)", "Pixel 8 (Android 15)", "Galaxy S22 (Android 13)", "Redmi Note 11 (Android 12)",
           "Moto G54 (Android 13)", "OnePlus 9 (Android 14)", "Galaxy A13 (Android 12)"]

ENTRY_STACKS = {
    "main": ["android.view.View.performClick(View.java:7659)", "android.os.Handler.handleCallback(Handler.java:958)",
             "android.os.Handler.dispatchMessage(Handler.java:99)", "android.os.Looper.loop(Looper.java:288)",
             "android.app.ActivityThread.main(ActivityThread.java:8177)",
             "java.lang.reflect.Method.invoke(Native Method)",
             "com.android.internal.os.ZygoteInit.main(ZygoteInit.java:971)"],
    "coroutine": ["kotlin.coroutines.jvm.internal.BaseContinuationImpl.resumeWith(ContinuationImpl.kt:33)",
                  "kotlinx.coroutines.DispatchedTask.run(DispatchedTask.kt:108)",
                  "kotlinx.coroutines.scheduling.CoroutineScheduler$Worker.runWorker(CoroutineScheduler.kt:793)",
                  "kotlinx.coroutines.scheduling.CoroutineScheduler$Worker.run(CoroutineScheduler.kt:749)"],
    "pool": ["java.util.concurrent.FutureTask.run(FutureTask.java:264)",
             "java.util.concurrent.ThreadPoolExecutor.runWorker(ThreadPoolExecutor.java:1145)",
             "java.util.concurrent.ThreadPoolExecutor$Worker.run(ThreadPoolExecutor.java:644)",
             "java.lang.Thread.run(Thread.java:1012)"],
    "lifecycle": ["android.app.Activity.performCreate(Activity.java:8595)",
                  "android.app.Instrumentation.callActivityOnCreate(Instrumentation.java:1456)",
                  "android.app.ActivityThread.performLaunchActivity(ActivityThread.java:3764)",
                  "android.os.Looper.loop(Looper.java:288)", "android.app.ActivityThread.main(ActivityThread.java:8177)"],
}
FRAMEWORK_ONLY = [
    ("java.lang.IndexOutOfBoundsException",
     lambda r, a: f"Inconsistency detected. Invalid item position {r.randint(0, 99)}(offset:{r.randint(0, 99)}).state:{r.randint(1, 99)} androidx.recyclerview.widget.RecyclerView{{{r.getrandbits(28):x} VFED..... #7f0a{r.randint(100, 999)} app:id/list}}",
     ["androidx.recyclerview.widget.RecyclerView$Recycler.tryGetViewHolderForPositionByDeadline(RecyclerView.java:6405)",
      "androidx.recyclerview.widget.RecyclerView$Recycler.getViewForPosition(RecyclerView.java:6340)",
      "androidx.recyclerview.widget.LinearLayoutManager.fill(LinearLayoutManager.java:1583)"]),
    ("android.os.TransactionTooLargeException", lambda r, a: f"data parcel size {r.randint(500000, 2000000)} bytes",
     ["android.os.BinderProxy.transactNative(Native Method)", "android.os.BinderProxy.transact(BinderProxy.java:584)",
      "android.app.IActivityTaskManager$Stub$Proxy.activityStopped(IActivityTaskManager.java:4520)"]),
    ("android.view.WindowManager$BadTokenException",
     lambda r, a: f"Unable to add window -- token android.os.BinderProxy@{r.getrandbits(28):x} is not valid; is your activity running?",
     ["android.view.ViewRootImpl.setView(ViewRootImpl.java:1265)", "android.view.WindowManagerGlobal.addView(WindowManagerGlobal.java:421)",
      "android.app.Dialog.show(Dialog.java:352)"]),
]


def uid(r: random.Random) -> str:
    return str(uuidlib.UUID(int=r.getrandbits(128)))


# (exception type, message(rng, app), platform frames above the throw site)
def exception_pool(app: "App"):
    return [
        ("java.lang.IllegalStateException", lambda r, a: f"Draft {uid(r)} already committed", []),
        ("java.lang.IllegalArgumentException", lambda r, a: f"Unknown entry kind: {r.choice(CAPS)}", []),
        ("java.lang.NullPointerException", lambda r, a: "", []),
        ("java.lang.NullPointerException",
         lambda r, a: f"Attempt to invoke virtual method 'java.lang.String {a.pkg}.model.Owner.getName()' on a null object reference", []),
        ("java.lang.IndexOutOfBoundsException", lambda r, a: f"Index: {r.randint(0, 40)}, Size: {r.randint(0, 40)}",
         ["java.util.ArrayList.get(ArrayList.java:437)"]),
        ("java.lang.NumberFormatException", lambda r, a: f'For input string: "{r.choice(WORDS)}{r.randint(1, 9)}"',
         ["java.lang.NumberFormatException.forInputString(NumberFormatException.java:67)",
          "java.lang.Integer.parseInt(Integer.java:654)"]),
        ("java.io.FileNotFoundException",
         lambda r, a: f"/data/user/0/{a.pkg}/cache/blobs/{uid(r)}.bin: open failed: ENOENT (No such file or directory)",
         ["libcore.io.IoBridge.open(IoBridge.java:574)", "java.io.FileInputStream.<init>(FileInputStream.java:160)"]),
        ("java.lang.ClassCastException", lambda r, a: f"{a.pkg}.model.Draft cannot be cast to {a.pkg}.model.Published", []),
        ("android.database.sqlite.SQLiteConstraintException",
         lambda r, a: "UNIQUE constraint failed: items.remote_id (code 2067 SQLITE_CONSTRAINT_UNIQUE)",
         ["android.database.sqlite.SQLiteConnection.nativeExecuteForLastInsertedRowId(Native Method)",
          "android.database.sqlite.SQLiteStatement.executeInsert(SQLiteStatement.java:90)"]),
        ("java.util.NoSuchElementException", lambda r, a: "List is empty.",
         ["kotlin.collections.CollectionsKt___CollectionsKt.first(_Collections.kt:214)"]),
        ("java.lang.ArithmeticException", lambda r, a: "divide by zero", []),
        ("org.json.JSONException", lambda r, a: f"No value for {r.choice(WORDS)}",       # lowercase variable word
         ["org.json.JSONObject.get(JSONObject.java:398)", "org.json.JSONObject.getString(JSONObject.java:559)"]),
        (f"{app.pkg}.net.HttpException",
         lambda r, a: f"HTTP {r.choice([500, 502, 503])} {r.choice(['GET', 'POST'])} https://api.{a.org}.com/v{r.randint(1, 3)}/items/{r.randint(1, 99999)}?page={r.randint(1, 9)}",
         []),
        ("java.lang.OutOfMemoryError",
         lambda r, a: f"Failed to allocate a {r.randint(10 ** 6, 9 * 10 ** 7)} byte allocation with {r.randint(10 ** 5, 10 ** 7)} free bytes and {r.randint(1, 60)}MB until OOM",
         ["android.graphics.Bitmap.nativeCreate(Native Method)", "android.graphics.Bitmap.createBitmap(Bitmap.java:1132)"]),
        ("java.lang.IllegalStateException", lambda r, a: f"Unknown mood: {r.choice(MOODS)}", []),  # lowercase enum value
        ("java.util.ConcurrentModificationException", lambda r, a: "",
         ["java.util.ArrayList$Itr.checkForComodification(ArrayList.java:1013)", "java.util.ArrayList$Itr.next(ArrayList.java:967)"]),
        ("java.net.SocketTimeoutException", lambda r, a: f"failed to connect to api.{a.org}.com/10.0.{r.randint(0, 9)}.{r.randint(1, 254)} (port 443) after {r.randint(1, 30) * 1000}ms",
         ["java.net.PlainSocketImpl.socketConnect(Native Method)", "okhttp3.internal.connection.RealConnection.connectSocket(RealConnection.kt:285)"]),
    ]


@dataclass
class App:
    pkg: str
    org: str


@dataclass
class Frame:
    cls: str          # fully qualified
    method: str

    def render(self, line: int) -> str:
        file = self.cls.rsplit(".", 1)[-1].split("$")[0]
        return f"{self.cls}.{self.method}({file}.kt:{line})"


@dataclass
class IssueSpec:
    key: str
    pattern: str
    exc: str
    msg: object
    above: list[str]                       # platform frames above the throw site
    sites: list[list[Frame]]               # alternative throw-site frame lists (top first)
    callers: list[list[Frame]]             # alternative caller chains
    entry: str
    fatal: bool
    weight: float
    weeks: set[int]
    wrap_prob: float = 0.0
    evolution: str | None = None
    evolve_release: int = 99
    framework_only: bool = False
    deep_cause: bool = False
    line_base: dict = field(default_factory=dict)


class Generator:
    def __init__(self, seed: int, weeks: int = 4, n_issues: int = 34):
        self.r = random.Random(seed)
        r = self.r
        org = r.choice(["acme", "lumen", "harbor", "quill", "orbit", "nimbus", "tandem", "fjord", "kestrel", "basalt"])
        name = r.choice(["notes", "fit", "bank", "reader", "music", "trips", "chat", "shop", "photos", "tasks"])
        self.app = App(f"{r.choice(['com', 'io', 'org', 'net', 'app'])}.{org}.{name}", org)
        self.weeks = weeks
        major = r.randint(2, 9)
        self.releases = [f"{major}.{m}.{r.randint(0, 2)}" for m in range(weeks + 1)]
        self.users = [f"u_{r.randint(10000, 99999)}" for _ in range(1200)]
        self.used_classes: set[str] = set()
        self.issues: list[IssueSpec] = []
        self._make_issues(n_issues)

    # ------------------------------------------------------------ naming
    def cls(self, role: str | None = None, noun: str | None = None) -> str:
        r = self.r
        for _ in range(200):
            n = noun or r.choice(NOUNS)
            ro = role or r.choice(ROLES)
            fq = f"{self.app.pkg}.{n.lower()}.{n}{ro}"
            if fq not in self.used_classes:
                self.used_classes.add(fq)
                return fq
            noun = None
        return f"{self.app.pkg}.misc.X{len(self.used_classes)}{r.choice(ROLES)}"

    def method(self, cls: str) -> str:
        noun = cls.rsplit(".", 1)[-1]
        noun = next((noun[:-len(ro)] for ro in ROLES if noun.endswith(ro)), noun)
        return f"{self.r.choice(VERBS)}{noun}"

    def chain(self, n: int) -> list[Frame]:
        frames = []
        for _ in range(n):
            c = self.cls()
            if self.r.random() < 0.3:     # coroutine lambda class, as Kotlin compiles it
                frames.append(Frame(f"{c}${self.r.choice(VERBS)}$1", "invokeSuspend"))
            else:
                frames.append(Frame(c, self.method(c)))
        return frames

    # ------------------------------------------------------------ issues
    def _spec(self, key, pattern, **kw) -> IssueSpec:
        r = self.r
        pool = exception_pool(self.app)
        exc, msg, above = r.choice(pool)
        site_cls = self.cls()
        spec = IssueSpec(key=key, pattern=pattern, exc=exc, msg=msg, above=list(above),
                         sites=[[Frame(site_cls, self.method(site_cls))]], callers=[self.chain(r.randint(1, 3))],
                         entry=r.choice(list(ENTRY_STACKS)), fatal=r.random() < 0.65,
                         weight=r.paretovariate(1.2), weeks=self._weeks(), wrap_prob=0.5 if r.random() < 0.25 else 0.0)
        for k, v in kw.items():
            setattr(spec, k, v)
        return spec

    def _weeks(self) -> set[int]:
        r = self.r
        start = 0 if r.random() < 0.7 else r.randint(1, self.weeks - 1)
        weeks = {w for w in range(start, self.weeks) if r.random() < 0.85} or {start}
        return weeks

    def _make_issues(self, n: int) -> None:
        r = self.r
        k = 0

        def key():
            nonlocal k
            k += 1
            return f"S{k:03d}"

        while len(self.issues) < n:
            p = r.random()
            if p < 0.45:
                self.issues.append(self._spec(key(), "plain"))
            elif p < 0.55:
                s = self._spec(key(), "multi_site")
                c = s.sites[0][0].cls
                s.sites = [[Frame(c, self.method(c))] for _ in range(3)]
                self.issues.append(s)
            elif p < 0.65:
                s = self._spec(key(), "multi_caller")
                s.callers = [self.chain(r.randint(1, 2)) for _ in range(2)]
                self.issues.append(s)
            elif p < 0.71:      # two issues: Base class accessor read by two callers
                noun = r.choice(NOUNS)
                base = f"{self.app.pkg}.ui.Base{r.choice(['Fragment', 'Activity', 'Screen'])}"
                acc = [Frame(base, f"get{noun}")]
                for _ in range(2):
                    s = self._spec(key(), "accessor_pair", exc="kotlin.UninitializedPropertyAccessException",
                                   msg=(lambda nn: lambda rr, a: f"lateinit property {nn.lower()} has not been initialized")(noun),
                                   above=["kotlin.jvm.internal.Intrinsics.throwUninitializedPropertyAccessException(Intrinsics.kt:23)"],
                                   sites=[acc], fatal=True)
                    self.issues.append(s)
            elif p < 0.77:      # two issues sharing a helper, told apart by message or fatality
                helper = self.cls("Helper")
                site = [Frame(helper, self.method(helper))]
                a = self._spec(key(), "helper_pair", sites=[site])
                b = self._spec(key(), "helper_pair", sites=[site], exc=a.exc, above=a.above)
                if r.random() < 0.5:
                    b.fatal = not a.fatal
                    b.msg = a.msg
                else:
                    b.fatal = a.fatal
                    b.msg = (lambda m: lambda rr, ap: "Malformed input: " + m(rr, ap))(a.msg)
                self.issues += [a, b]
            elif p < 0.80:      # adversarial: same helper, same message, same fatality, different callers
                helper = self.cls("Utils")
                site = [Frame(helper, self.method(helper))]
                a = self._spec(key(), "hard_pair", sites=[site])
                b = self._spec(key(), "hard_pair", sites=[site], exc=a.exc, msg=a.msg, above=a.above, fatal=a.fatal)
                self.issues += [a, b]
            elif p < 0.88:
                # Each framework-only template at most once per app: two issues with byte-identical
                # traces cannot be told apart by anyone, so they would not be a fair test.
                unused = [t for t in FRAMEWORK_ONLY if t[0] not in {s.exc for s in self.issues}]
                if not unused:
                    continue
                exc, msg, above = r.choice(unused)
                self.issues.append(self._spec(key(), "framework_only", exc=exc, msg=msg, above=above,
                                              framework_only=True, sites=[[]], callers=[[]]))
            else:
                self.issues.append(self._spec(key(), "deep_cause", deep_cause=True,
                                              exc="java.net.SocketException", msg=lambda rr, a: "Connection reset",
                                              above=["java.net.SocketInputStream.read(SocketInputStream.java:184)",
                                                     "okio.InputStreamSource.read(JvmOkio.kt:94)"]))
        # release evolution for a subset of issues with app frames
        kinds = ["rename_class", "rename_method", "move_package", "lambda_shift", "extract_method", "type_change", "wrap"]
        for s in self.issues:
            if s.framework_only or s.pattern in ("accessor_pair", "hard_pair", "helper_pair") or r.random() > 0.45:
                continue
            s.evolution = r.choice(kinds)
            s.evolve_release = r.randint(2, self.weeks)
            if s.evolution == "type_change" and (s.exc != "java.lang.NullPointerException" or s.above):
                s.evolution = "rename_method"

    # ------------------------------------------------------------ rendering
    def _evolved_frames(self, s: IssueSpec, release_idx: int, site: list[Frame], callers: list[Frame]):
        site, callers = list(site), list(callers)
        if release_idx < s.evolve_release or not site:
            return site, callers
        ev = s.evolution
        f0 = site[0]
        pkg, simple = f0.cls.rsplit(".", 1)
        if ev == "rename_class":
            role = next((ro for ro in ROLES if simple.endswith(ro)), "")
            new = simple[:-len(role)] + RENAMED_ROLE.get(role, "Impl") if role else simple + "Impl"
            site = [Frame(f"{pkg}.{new}", f.method) for f in site]
        elif ev == "rename_method":
            verb = next((v for v in VERBS if f0.method.startswith(v)), None)
            if verb:
                site = [Frame(f.cls, RENAMED_VERB[verb] + f.method[len(verb):]) for f in site]
        elif ev == "move_package":
            site = [Frame(f"{pkg}.internal.{simple}", f.method) for f in site]
        elif ev == "lambda_shift":
            callers = [Frame(c.cls.replace("$1", "$2"), c.method) for c in callers]
        elif ev == "extract_method":
            site = [Frame(f0.cls, f0.method + "Internal")] + site
        return site, callers

    def _line(self, s: IssueSpec, frame_text: str, release_idx: int) -> int:
        base = s.line_base.setdefault(frame_text, self.r.randint(20, 400))
        return base + release_idx * 7          # line numbers shift every release

    def render_trace(self, s: IssueSpec, release_idx: int) -> str:
        r = self.r
        a = self.app
        site = r.choice(s.sites)
        callers = r.choice(s.callers)
        site, callers = self._evolved_frames(s, release_idx, site, callers)
        exc = s.exc
        message = s.msg(r, a)
        if s.evolution == "type_change" and release_idx >= s.evolve_release:
            exc, message = "java.lang.IllegalArgumentException", "Required value was null."
        app_frames = [f"{f.render(self._line(s, f.cls + f.method, release_idx))}" for f in site + callers]
        entry = list(ENTRY_STACKS[s.entry])
        if r.random() < 0.3:
            entry = entry[:-1]                  # devices differ slightly in platform frames
        platform_above = [p.replace(":", f":{r.randint(0, 3)}", 0) if False else p for p in s.above]
        head = f"{exc}: {message}" if message else exc
        if s.deep_cause:
            outer = f"{a.pkg}.sync.SyncException: Sync failed for {r.randint(1, 9)} items"
            lines = [outer] + [f"\tat {x}" for x in app_frames + entry]
            lines += [f"Caused by: {head}"] + [f"\tat {x}" for x in platform_above]
            lines.append(f"\t... {len(app_frames) + len(entry)} more")
            return "\n".join(lines)
        body = [f"\tat {x}" for x in platform_above + app_frames + entry]
        wrapped = (s.wrap_prob and r.random() < s.wrap_prob) or (s.evolution == "wrap" and release_idx >= s.evolve_release)
        if wrapped:
            wrapper = r.choice([f"java.lang.RuntimeException: Unable to start activity ComponentInfo{{{a.pkg}/{a.pkg}.MainActivity}}: {head}",
                                f"java.util.concurrent.ExecutionException: {head}",
                                f"{a.pkg}.core.TaskFailedException: task failed"])
            outer = [wrapper] + [f"\tat {x}" for x in entry[:3]]
            return "\n".join(outer + [f"Caused by: {head}"] + body[:len(body) - len(entry)] + [f"\t... {len(entry)} more"])
        if r.random() < 0.02:
            body.append(f"\tSuppressed: java.io.IOException: close failed\n\t\tat java.io.FileOutputStream.close(FileOutputStream.java:372)\n\t\t... 3 more")
        return "\n".join([head] + body)

    # ------------------------------------------------------------ files
    def generate(self, out_dir: str, reports_per_week: int) -> None:
        r = self.r
        os.makedirs(out_dir, exist_ok=True)
        truth = open(os.path.join(out_dir, "truth.tsv"), "w", encoding="utf-8")
        for w in range(self.weeks):
            active = [s for s in self.issues if w in s.weeks]
            weights = [s.weight for s in active]
            blocks = []
            for _ in range(reports_per_week):
                s = r.choices(active, weights)[0]
                release_idx = w + 1 if r.random() < 0.6 else w        # old and new release mixed
                rid = f"x_{r.getrandbits(40):010x}"
                user = r.choice(self.users[: 200 + int(s.weight * 30)])
                fields = [f"time: 2026-12-{w * 7 + r.randint(1, 7):02d}T{r.randint(0, 23):02d}:{r.randint(0, 59):02d}:{r.randint(0, 59):02d}Z",
                          f"release: {self.releases[release_idx]}"]
                if r.random() > 0.015:
                    fields.append(f"user: {user}")
                fields += [f"device: {r.choice(DEVICES)}", f"crashed: {'yes' if s.fatal else 'no'}"]
                if r.random() < 0.1:
                    r.shuffle(fields)                                  # field order is not guaranteed
                block = f"=== report {rid} ===\n" + "\n".join(fields) + "\n\n" + self.render_trace(s, release_idx) + "\n"
                truth.write(f"{rid}\t{s.key}\t{s.pattern}\t{s.evolution or '-'}\n")
                blocks.append(block)
                # messiness
                x = r.random()
                if x < 0.01:
                    blocks.append(block)                                # exact duplicate
                elif x < 0.013:
                    cut = r.randint(len(f"=== report {rid} ===") + 2, len(block) // 3)
                    blocks.insert(len(blocks) - 1, block[:cut] + "\n")  # truncated copy first, full copy later
                elif x < 0.016:
                    blocks.append(f"=== report x_bad{r.getrandbits(20):05x} ===\ntime: {r.choice(['yesterday', '2026-13-45T99:00:00Z', ''])}\nrelease: 1\ndevice: d\ncrashed: yes\n\n{head_only(block)}\n")
                elif x < 0.018:
                    blocks.append(r.choice(["garbage line from a proxy\n", "<html><body>502 Bad Gateway</body></html>\n", "\n\n\n"]))
            text = "\n".join(blocks)
            raw = text.replace("\n", "\r\n") if w == 1 else text           # one file with CRLF line endings
            data = (b"\xef\xbb\xbf" if w == 2 else b"") + raw.encode("utf-8")  # one file with a BOM
            with open(os.path.join(out_dir, f"week{w + 1}.txt"), "wb") as f:
                f.write(data)
        truth.close()


def head_only(block: str) -> str:
    trace = block.split("\n\n", 1)[1] if "\n\n" in block else ""
    return trace


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--reports-per-week", type=int, default=1500)
    args = ap.parse_args()
    g = Generator(args.seed, args.weeks)
    g.generate(args.out_dir, args.reports_per_week)
    print(f"app {g.app.pkg}: {len(g.issues)} issues -> {args.out_dir}")


if __name__ == "__main__":
    main()
