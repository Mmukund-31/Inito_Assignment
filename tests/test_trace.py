from crashcat.trace import parse_frame, parse_trace, trace_problem


def lines(s: str) -> list[str]:
    return s.strip("\n").split("\n")


def test_frame_variants():
    f = parse_frame("at com.app.ui.Foo.bar(Foo.kt:12)")
    assert (f.symbol, f.file, f.line, f.class_name, f.method) == ("com.app.ui.Foo.bar", "Foo.kt", 12, "com.app.ui.Foo", "bar")
    assert parse_frame("at java.base/java.lang.Thread.run(Thread.java:833)").symbol == "java.lang.Thread.run"
    assert parse_frame("at a.B.c(Native Method)").file is None
    assert parse_frame("at a.B.c(Unknown Source)").line is None
    assert parse_frame("at a.B.c(B.kt)").file == "B.kt"
    assert parse_frame("at a.B.c").symbol == "a.B.c"
    assert parse_frame("java.lang.Foo: at bar") is None


def test_caused_by_chain_root_is_innermost():
    t = parse_trace(lines("""
java.lang.RuntimeException: Sync failed
\tat com.app.SyncWorker.doWork(SyncWorker.kt:67)
Caused by: java.io.IOException: unexpected end of stream
\tat com.app.Api.push(Api.kt:63)
\t... 8 more
Caused by: java.net.SocketException: Socket closed
\tat java.net.SocketInputStream.read(SocketInputStream.java:184)
\t... 14 more
"""))
    assert [l.type for l in t.chain] == ["java.lang.RuntimeException", "java.io.IOException", "java.net.SocketException"]
    assert t.root.message == "Socket closed"
    assert [l.kind for l in t.chain] == ["top", "cause", "cause"]


def test_suppressed_is_not_the_root_cause():
    t = parse_trace(lines("""
java.util.zip.ZipException: invalid entry compressed size
\tat com.app.BackupImporter.readEntry(BackupImporter.kt:44)
\tSuppressed: java.io.IOException: write failed: ENOSPC
\t\tat libcore.io.IoBridge.write(IoBridge.java:651)
\t\t... 7 more
"""))
    assert t.root.type == "java.util.zip.ZipException"
    assert len(t.suppressed) == 1 and t.suppressed[0].type == "java.io.IOException"
    assert len(t.root.frames) == 1


def test_caused_by_nested_in_suppressed_stays_suppressed():
    t = parse_trace(lines("""
a.TopException: x
\tat a.B.c(B.kt:1)
\tSuppressed: a.SupException
\t\tat a.B.d(B.kt:2)
\tCaused by: a.SupCause
\t\tat a.B.e(B.kt:3)
Caused by: a.RealCause: y
\tat a.B.f(B.kt:4)
"""))
    assert [l.type for l in t.chain] == ["a.TopException", "a.RealCause"]
    assert [l.type for l in t.suppressed] == ["a.SupException", "a.SupCause"]


def test_multiline_message_is_joined():
    t = parse_trace(lines("""
com.app.ApiException: HTTP 500 for GET https://x/y
{"error":"internal","request_id":"7ba3f575"}
\tat com.app.ApiException$Companion.from(ApiException.kt:30)
"""))
    assert t.root.message == 'HTTP 500 for GET https://x/y\n{"error":"internal","request_id":"7ba3f575"}'
    assert len(t.root.frames) == 1


def test_problems():
    assert trace_problem(parse_trace([])) == "missing stack trace"
    assert trace_problem(parse_trace(["<html><body><h1>502 Bad Gateway</h1></body></html>"])) == "trace has no exception line"
    assert trace_problem(parse_trace(["java.io.IOException: closed"])) == "trace has no frames"
    assert trace_problem(parse_trace(["java.lang.X", "\tat a.B.c(B.kt:1)"])) is None


def test_exception_without_message_and_garbage_after_frames():
    t = parse_trace(lines("""
java.lang.NullPointerException
\tat com.app.Editor.save(Editor.kt:10)
some garbage line from a logger
"""))
    assert t.root.type == "java.lang.NullPointerException" and t.root.message == ""
    assert len(t.root.frames) == 1
