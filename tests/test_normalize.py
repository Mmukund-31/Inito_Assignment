import pytest

from crashcat.appframes import infer_app_prefixes, package_prefix
from crashcat.model import Frame
from crashcat.normalize import frame_key, message_template, name_tokens, normalize_class, normalize_method
from crashcat.parser import parse_text
from conftest import report


@pytest.mark.parametrize("a,b", [
    ("Draft bdd5824e-16f8-aa62-534d-b262f8824bc7 already committed",
     "Draft 0a1b2c3d-0000-1111-2222-333344445555 already committed"),
    ("Unknown entry type: VIDEO", "Unknown entry type: CHECKLIST"),
    ("No prompt pack quiet-letters for locale pt_BR", "No prompt pack brave-wins for locale en_GB"),
    ('Key "tag-family" was already used.', 'Key "tag-work" was already used.'),
    ("length=12; index=40", "length=3; index=3"),
    ("Font resource ID #0x7f090003 could not be retrieved.", "Font resource ID #0x7f0a0011 could not be retrieved."),
    ("ViewHolder{4c2a91 position=3}", "ViewHolder{1234567 position=12}"),
    ("/data/user/0/com.x/files/attachments/abc.jpg: open failed: ENOENT",
     "/data/user/10/com.x/files/attachments/9f0e.m4a: open failed: ENOENT"),
    ("HTTP 500 for GET https://api.x.app/v2/entries?since=17&cursor=f8",
     "HTTP 503 for GET https://api.x.app/v2/entries?cursor=aa&since=9"),
    ("Failed to allocate a 36725862 byte allocation with 5568190 free bytes and 26MB until OOM",
     "Failed to allocate a 512 byte allocation with 1 free bytes and 3MB until OOM"),
])
def test_same_template_for_varying_values(a, b):
    assert message_template(a) == message_template(b)


@pytest.mark.parametrize("a,b", [
    ("HTTP 500 for GET https://api.x.app/v2/me", "HTTP 500 for GET https://api.x.app/v2/entries?since=1"),
    ("Cannot round NaN value.", "integer overflow"),
    ("/data/files/attachments/a.jpg missing", "/data/cache/thumbs/a.jpg missing"),
])
def test_different_templates_stay_different(a, b):
    assert message_template(a) != message_template(b)


def test_template_uses_first_line_and_fixed_length():
    assert message_template('HTTP 500\n{"request_id":"1"}') == "<c> <n>"
    long_a = "Inconsistency " + " ".join(str(i) for i in range(200))
    long_b = "Inconsistency " + " ".join(str(i * 1000) for i in range(200))
    assert message_template(long_a) == message_template(long_b)


def test_template_never_leaks_internal_tokens():
    weird = "value " + chr(0xE000) + chr(0xE005) + " 12"
    assert message_template(weird) == "value <n>"


def test_frame_normalisation():
    assert normalize_class("com.a.EditorViewModel$onTextChanged$1") == normalize_class("com.a.EditorViewModel$onTextChanged$2")
    assert normalize_class("com.a.Foo$$ExternalSyntheticLambda0") == "com.a.Foo"
    assert normalize_method("onViewCreated$lambda$3") == "onViewCreated"
    assert normalize_method("lambda$onCreate$0") == "onCreate"
    assert frame_key(Frame("com.a.b.EditorViewModel$onSave$1.invokeSuspend")) == ("EditorViewModel", "invokeSuspend")
    assert frame_key(Frame("com.moved.pkg.FeedAdapter.bind")) == frame_key(Frame("com.a.FeedAdapter.bind"))


def test_name_tokens():
    assert name_tokens("DraftRepository.persistDraft") == ["draft", "repository", "persist", "draft"]
    assert name_tokens("HTTPClient") == ["http", "client"]


def test_package_prefix_and_inference_without_hardcoding():
    assert package_prefix("com.acme.notes.ui.Foo.bar") == "com.acme."
    assert package_prefix("Foo.bar") is None
    trace = ("java.lang.IllegalStateException: x\n"
             "\tat okhttp3.Call.execute(Call.kt:1)\n"
             "\tat org.acme.notes.Sync.run(Sync.kt:2)\n"
             "\tat android.os.Looper.loop(Looper.java:3)\n")
    reports = [pb.report for pb in parse_text(report(rid="r1", trace=trace))]
    assert infer_app_prefixes(reports) == ("org.acme.",)


def test_inference_falls_back_to_library_prefix_when_nothing_else():
    trace = "java.lang.IllegalStateException: x\n\tat com.google.myapp.Foo.run(Foo.kt:2)\n"
    reports = [pb.report for pb in parse_text(report(trace=trace))]
    assert infer_app_prefixes(reports) == ("com.google.",)


# ---------------------------------------------------------------- normalisation that could cause accidental merges
@pytest.mark.parametrize("a,b", [
    # URLs: the endpoint (host and path) is identity
    ("HTTP 500 for GET https://api.x.app/v2/me", "HTTP 500 for GET https://cdn.x.app/v2/me"),
    ("HTTP 500 for GET https://api.x.app/v2/me", "HTTP 500 for GET https://api.x.app/v2/settings"),
    # file paths: the directory says what was being read
    ("/data/user/0/com.x/files/attachments/a.jpg: open failed: ENOENT",
     "/data/user/0/com.x/cache/thumbnails/a.jpg: open failed: ENOENT"),
    # structural words that look like constants but carry meaning
    ("Expected BEGIN_OBJECT but was STRING at path $.mood", "Expected BEGIN_ARRAY but was STRING at path $.mood"),
    # plain words are never placeholders
    ("Unable to resolve host", "Connection refused"),
    ("lateinit property binding has not been initialized", "lateinit property adapter has not been initialized"),
])
def test_meaningful_differences_survive_normalisation(a, b):
    assert message_template(a) != message_template(b)


@pytest.mark.parametrize("a,b", [
    # Deliberately the same: these vary inside a single labelled issue (labelled-sample.txt)
    ("HTTP 500 for GET https://api.x.app/v2/entries", "HTTP 503 for GET https://api.x.app/v2/entries"),
    ("Unknown entry type: VIDEO", "Unknown entry type: CHECKLIST"),
    # values: quoted strings, short mixed ids, numbers with units
    ("Key 'a1' missing in 'settings'", "Key 'theme' missing in 'profile'"),
    ("Draft 9d1c already committed", "Draft 77af already committed"),
    ("stack size 8192KB", "stack size 1040KB"),
    ("timeout after 30.5s", "timeout after 2s"),
])
def test_variable_values_share_a_template(a, b):
    assert message_template(a) == message_template(b)


def test_shared_template_is_still_split_by_location(tmp_file):
    """Normalisation may give two different bugs the same template; the throw site keeps them apart."""
    from crashcat.session import Session

    def t(cls):
        return (f"java.lang.IllegalArgumentException: Unknown value: RED\n"
                f"\tat com.acme.app.{cls}.parse({cls}.kt:3)\n\tat com.acme.app.Main.run(Main.kt:9)\n")
    s = Session()
    s.load(tmp_file(report("r1", trace=t("ColorParser")) + report("r2", trace=t("SizeParser").replace("RED", "XL"))))
    assert len(s.tracker.issues) == 2
