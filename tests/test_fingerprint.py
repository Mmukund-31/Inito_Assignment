from crashcat.fingerprint import extract_features, is_delegating
from crashcat.parser import parse_text
from conftest import report

APP = ("com.acme.",)


def features(trace, crashed="yes"):
    pb = parse_text(report(trace=trace, crashed=crashed))[0]
    assert pb.is_valid, pb.invalid_reason
    return extract_features(pb.report, APP)


def sig(trace, crashed="yes"):
    return features(trace, crashed).signature()


T = "\tat "


def test_line_numbers_and_throw_site_in_same_class_do_not_matter():
    a = sig(f"java.lang.OutOfMemoryError: Failed to allocate a 100 byte allocation\n{T}com.acme.img.ImageLoader.readAll(ImageLoader.kt:176)\n{T}com.acme.img.ImageLoader.decode(ImageLoader.kt:100)\n{T}com.acme.img.ImageCache.load(ImageCache.kt:52)")
    b = sig(f"java.lang.OutOfMemoryError: Failed to allocate a 999 byte allocation\n{T}com.acme.img.ImageLoader.scale(ImageLoader.kt:80)\n{T}com.acme.img.ImageCache.load(ImageCache.kt:60)")
    assert a == b


def test_wrapper_exceptions_are_unwrapped_to_root_cause():
    plain = sig(f"java.lang.NullPointerException: boom\n{T}com.acme.ui.ThemeManager.apply(ThemeManager.kt:10)\n{T}com.acme.MainActivity.onCreate(MainActivity.kt:5)")
    wrapped = sig("java.lang.RuntimeException: Unable to start activity ComponentInfo{x}\n"
                  f"{T}android.app.ActivityThread.performLaunchActivity(ActivityThread.java:1)\n"
                  f"Caused by: java.lang.NullPointerException: boom\n{T}com.acme.ui.ThemeManager.apply(ThemeManager.kt:12)\n"
                  f"{T}com.acme.MainActivity.onCreate(MainActivity.kt:5)\n\t... 3 more")
    assert plain == wrapped


def test_app_frames_found_through_elided_frames_of_the_cause():
    # The root cause only shows platform frames; its stack continues in the enclosing exception.
    f = features("java.lang.RuntimeException: Sync failed\n"
                 f"{T}com.acme.sync.SyncWorker.doWork(SyncWorker.kt:67)\n"
                 "Caused by: java.io.IOException: closed\n"
                 f"{T}okio.Buffer.read(Buffer.kt:1)\n{T}com.acme.net.ApiClient.execute(ApiClient.kt:55)\n{T}com.acme.sync.SyncWorker.doWork(SyncWorker.kt:61)\n"
                 "Caused by: java.net.SocketException: Socket closed\n"
                 f"{T}java.net.SocketInputStream.read(SocketInputStream.java:184)\n\t... 2 more")
    assert f.root_type == "java.net.SocketException"
    assert f.units[:2] == ("ApiClient", "SyncWorker")


def test_shared_accessor_is_split_by_caller():
    def t(caller):
        return (f"kotlin.UninitializedPropertyAccessException: lateinit property binding has not been initialized\n"
                f"{T}kotlin.jvm.internal.Intrinsics.throwUninitializedProperty(Intrinsics.kt:1)\n"
                f"{T}com.acme.ui.BaseFragment.getBinding(BaseFragment.kt:20)\n{T}com.acme.{caller}(X.kt:9)")
    assert sig(t("profile.ProfileFragment.onDestroyView")) != sig(t("search.SearchFragment.onResume"))
    assert is_delegating(("BaseFragment", "getBinding")) and is_delegating(("Foo", "requireUser"))
    assert not is_delegating(("EntryCache", "prune")) and not is_delegating(("Settings", "getaway"))


def test_same_bug_from_two_callers_stays_together():
    def t(caller):
        return (f"java.util.ConcurrentModificationException\n{T}java.util.ArrayList$Itr.next(ArrayList.java:1)\n"
                f"{T}com.acme.data.EntryCache.prune(EntryCache.kt:30)\n{T}com.acme.{caller}(X.kt:9)")
    assert sig(t("feed.FeedViewModel.refresh")) == sig(t("sync.SyncWorker.applyRemote"))


def test_fatal_and_caught_are_different_issues():
    t = f"java.lang.IllegalStateException: x\n{T}com.acme.A.b(A.kt:1)"
    assert sig(t, "yes") != sig(t, "no")


def test_message_template_separates_endpoints():
    t = "com.acme.net.ApiException: HTTP 500 for GET https://api.acme.app/v2/{}\n" + f"{T}com.acme.net.ApiException.from(ApiException.kt:30)"
    assert sig(t.format("me")) != sig(t.format("entries?since=1"))


def test_no_app_frames_uses_platform_frames():
    f = features("android.os.TransactionTooLargeException: data parcel size 123 bytes\n"
                 f"{T}android.os.BinderProxy.transactNative(Native Method)\n{T}android.os.BinderProxy.transact(BinderProxy.java:1)")
    assert not f.has_app_frames
    assert "~BinderProxy.transactNative" in f.signature()


def test_code_moved_to_another_package_keeps_signature():
    t = f"java.lang.IllegalArgumentException: Cannot round NaN value.\n{T}com.acme.{{}}.MoodChart.drawAverage(MoodChart.kt:102)"
    assert sig(t.format("insights")) == sig(t.format("charts.v2"))
