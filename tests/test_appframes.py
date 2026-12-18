"""App package detection on apps that do not look like the sample app."""
from conftest import report
from crashcat.appframes import infer_app_prefixes, is_app_frame, package_prefix
from crashcat.fingerprint import extract_features
from crashcat.model import Frame
from crashcat.parser import parse_text


def reports_with(stacks: list[tuple[int, list[str]]]):
    """stacks: (number of reports, frame symbols top first). Returns parsed reports."""
    text, n = "", 0
    for count, frames in stacks:
        trace = "java.lang.IllegalStateException: x\n" + "".join(f"\tat {f}(F.kt:{i})\n" for i, f in enumerate(frames))
        for _ in range(count):
            n += 1
            text += report(f"r{n}", trace=trace)
    return [pb.report for pb in parse_text(text) if pb.is_valid]


LOOPER = "android.os.Looper.loop"


def test_multi_module_app_under_one_root():
    rs = reports_with([(30, ["com.acme.app.feed.FeedAdapter.bind", LOOPER]),
                       (20, ["com.acme.core.db.Dao.insert", "com.acme.app.feed.FeedRepo.save", LOOPER]),
                       (10, ["com.acme.design.Button.draw", LOOPER])])
    assert infer_app_prefixes(rs) == ("com.acme.",)


def test_modules_under_different_roots_are_all_found_even_when_small():
    rs = reports_with([(80, ["com.acme.app.Main.run", LOOPER]),
                       (10, ["io.acmekit.sync.Uploader.push", "com.acme.app.SyncWorker.doWork", LOOPER]),
                       (6, ["de.acme.billing.Checkout.pay", "com.acme.app.Cart.buy", LOOPER])])
    assert infer_app_prefixes(rs) == ("com.acme.", "de.acme.", "io.acmekit.")


def test_known_library_in_every_trace_is_not_the_app():
    rs = reports_with([(50, ["okhttp3.internal.RealCall.execute", "com.shop.net.Api.get", LOOPER]),
                       (50, ["okhttp3.internal.RealCall.execute", "retrofit2.OkHttpCall.execute", "com.shop.cart.Cart.load", LOOPER])])
    assert infer_app_prefixes(rs) == ("com.shop.",)


def test_unlisted_library_mistaken_for_app_is_still_split_by_its_app_caller():
    """`net.fastwire` is not on the library list and is in every trace, so it is learned as app code.
    The call from com.shop into net.fastwire crosses a package root, so the app caller joins the location
    and two features failing inside the library stay two issues."""
    rs = reports_with([(40, ["net.fastwire.Engine.call", "com.shop.sync.SyncApi.push", LOOPER]),
                       (40, ["net.fastwire.Engine.call", "com.shop.feed.FeedApi.load", LOOPER])])
    prefixes = infer_app_prefixes(rs)
    assert prefixes == ("com.shop.", "net.fastwire.")
    sigs = {extract_features(r, prefixes).signature() for r in rs}
    assert len(sigs) == 2 and all("Engine>" in s for s in sigs)


def test_same_root_call_does_not_extend_location():
    rs = reports_with([(5, ["com.shop.cart.CartStore.save", "com.shop.cart.CartViewModel.add", LOOPER])])
    f = extract_features(rs[0], infer_app_prefixes(rs))
    assert not f.crosses_root and f.location() == "CartStore"


def test_capitalised_package_names():
    assert package_prefix("com.Acme.App.ui.Main.run") == "com.Acme."
    rs = reports_with([(10, ["com.Acme.App.ui.Main.run", "com.google.android.gms.Task.run", "com.android.internal.os.ZygoteInit.main"])])
    prefixes = infer_app_prefixes(rs)
    assert prefixes == ("com.Acme.",)
    assert not is_app_frame(Frame("com.android.internal.os.ZygoteInit.main", None, None), prefixes)


def test_broad_prefix_never_claims_platform_or_library_frames():
    broad = ("com.",)
    assert is_app_frame(Frame("com.acme.Main.run", None, None), broad)
    assert not is_app_frame(Frame("com.android.internal.os.ZygoteInit.main", None, None), broad)
    assert not is_app_frame(Frame("com.google.gson.Gson.fromJson", None, None), broad)
    assert is_app_frame(Frame("com.google.myapp.Main.run", None, None), ("com.google.",))


def test_single_segment_and_default_package():
    assert package_prefix("app.MainActivity.onCreate") == "app."
    assert package_prefix("MainActivity.onCreate") is None
    rs = reports_with([(5, ["MainActivity.onCreate", LOOPER])])
    assert infer_app_prefixes(rs) == ()                 # no package at all: platform-frame fallback is used
    assert extract_features(rs[0], ()).location().startswith("~")
