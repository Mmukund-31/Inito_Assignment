import collections
import random
from datetime import datetime, timezone

import pytest

from conftest import data_file, report, requires_data
from crashcat.parser import (DUPLICATE, INVALID, VALID, classify, parse_file, parse_text, parse_time)


def only(text):
    blocks = parse_text(text)
    assert len(blocks) == 1
    return blocks[0]


def run_classify(blocks, seen=None):
    seen = set() if seen is None else seen
    return [status for status, _ in classify(blocks, seen.__contains__, seen.add)]


# ---------- valid reports ----------

def test_valid_report_fields():
    r = only(report()).report
    assert r.id == "r_1" and r.release == "4.1.0" and r.device == "Pixel 8" and r.crashed is True
    assert r.user == "u_1"
    assert r.time == datetime(2026, 11, 2, 9, 23, tzinfo=timezone.utc)
    assert r.trace.root.type == "java.lang.IllegalArgumentException"


def test_missing_or_empty_user_is_still_valid():
    assert only(report(user=None)).report.user is None
    assert only(report(user="")).report.user is None


def test_extra_fields_and_field_case_are_tolerated():
    r = only(report(extra="issue_id: issue-08\nlocale: en_GB").replace("crashed:", "Crashed:")).report
    assert r is not None and r.crashed is True


def test_crashed_no_means_caught():
    assert only(report(crashed="no")).report.crashed is False
    assert only(report(crashed="NO")).report.crashed is False


def test_time_normalised_to_utc():
    assert parse_time("2026-11-02T10:23:00+01:00") == datetime(2026, 11, 2, 9, 23, tzinfo=timezone.utc)
    assert parse_time("2026-11-02 09:23:00") == datetime(2026, 11, 2, 9, 23, tzinfo=timezone.utc)
    assert parse_time("2026-11-02T09:23:00.123Z").microsecond == 123000


@pytest.mark.parametrize("bad", ["yesterday", "2", "20", "2026-11-04T", "2026-11-03T16:24:0",
                                 "2026-13-45T99:00:00Z", "2026-02-30T10:00:00Z", ""])
def test_unparseable_times(bad):
    assert parse_time(bad) is None


# ---------- invalid reports (each one seen in the real data) ----------

@pytest.mark.parametrize("text,reason", [
    (report(rid=""), "missing or malformed report id"),                      # `=== report  ===`
    (report().replace("=== report r_1 ===", "=== report ==="), "missing or malformed report id"),
    (report(time="yesterday"), "unparseable time"),
    (report(time="2026-13-45T99:00:00Z"), "unparseable time"),
    (report(time=None), "missing time"),
    (report(release=None), "missing release"),
    (report(release=""), "missing release"),
    (report(device=None), "missing device"),
    (report(crashed=None), "missing crashed"),
    (report(crashed="maybe"), "bad crashed value"),
    (report(trace=""), "missing stack trace"),
    (report(trace="<html><body><h1>502 Bad Gateway</h1></body></html>"), "trace has no exception line"),
    (report(trace="java.io.IOException: closed"), "trace has no frames"),
])
def test_invalid_reports(text, reason):
    pb = only(text)
    assert not pb.is_valid and pb.invalid_reason == reason


def test_truncated_report_is_invalid():
    # Real example: the block stops in the middle of the `device` key.
    pb = only("=== report r_2752932b ===\ntime: 2026-11-06T17:48:15Z\nrelease: 4.1.0\nuser: u_95713\nde\n")
    assert not pb.is_valid


# ---------- duplicates ----------

def test_duplicate_within_file():
    blocks = parse_text(report("r_1") + report("r_2") + report("r_1"))
    assert run_classify(blocks) == [VALID, VALID, DUPLICATE]


def test_duplicate_across_files_uses_shared_seen_set():
    seen = set()
    assert run_classify(parse_text(report("r_1")), seen) == [VALID]
    assert run_classify(parse_text(report("r_1") + report("r_9")), seen) == [DUPLICATE, VALID]


def test_truncated_copy_does_not_claim_the_id():
    truncated = "=== report r_7 ===\ntime: 2026-11-06T17:48:15Z\nrelease: 4.1.0\nde\n"
    assert run_classify(parse_text(truncated + report("r_7"))) == [INVALID, VALID]
    # and the other way around: a later truncated copy is invalid, not a duplicate
    assert run_classify(parse_text(report("r_8") + truncated.replace("r_7", "r_8"))) == [VALID, INVALID]


def test_invalid_reports_with_same_empty_id_are_all_invalid():
    blocks = parse_text(report(rid="") + report(rid=""))
    assert run_classify(blocks) == [INVALID, INVALID]


# ---------- messy input ----------

def test_crlf_bom_and_garbage_before_first_header(tmp_file):
    text = "some log noise\nmore noise\n" + report("r_1") + report("r_2")
    path = tmp_file(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode())
    statuses = [pb.is_valid for pb in parse_file(path)]
    assert statuses == [True, True]


def test_utf16_file(tmp_file):
    path = tmp_file((report("r_1")).encode("utf-16"))
    assert [pb.is_valid for pb in parse_file(path)] == [True]


def test_missing_blank_line_between_fields_and_trace():
    text = report().replace("crashed: yes\n\n", "crashed: yes\n")
    assert only(text).is_valid


@pytest.mark.parametrize("content", [b"", b"\x00\x01\x02\xff\xfe" * 1000, "∑ unicode ☃ only\n".encode(),
                                     b"=== report r_1 ===\n", b"x" * 2_000_000,
                                     ("=== report r_1 ===\n" + "\tat a.B.c(B.kt:1)\n" * 20000).encode()],
                         ids=["empty", "binary", "unicode-only", "header-only", "huge-line", "huge-block"])
def test_weird_files_never_crash(tmp_file, content):
    list(parse_file(tmp_file(content)))


def test_unicode_in_fields_and_messages():
    r = only(report(device="Galaxy “Ultra” ☃", trace="java.lang.IllegalStateException: naïve café ✓\n\tat a.B.c(B.kt:1)")).report
    assert "café" in r.trace.root.message


# ---------- real data ----------

@requires_data
def test_week1_counts_reconcile():
    seen = set()
    counts = collections.Counter(s for s, _ in classify(parse_file(str(data_file("reports-week1.txt"))),
                                                        seen.__contains__, seen.add))
    # 5598 blocks = 5525 added + 54 exact duplicates + 19 invalid (see EXPERIMENTS.md, Phase 2)
    assert counts == {VALID: 5525, DUPLICATE: 54, INVALID: 19}


@requires_data
def test_real_truncated_then_complete_report_is_kept():
    seen = set()
    results = [(s, pb.raw_id) for s, pb in classify(parse_file(str(data_file("reports-week1.txt"))),
                                                    seen.__contains__, seen.add) if pb.raw_id == "r_2752932b"]
    assert [s for s, _ in results] == [INVALID, VALID]


@requires_data
def test_fuzz_corrupted_real_file_never_crashes():
    raw = data_file("reports-week1.txt").read_bytes()[:400_000]
    rng = random.Random(1234)
    for _ in range(25):
        b = bytearray(raw)
        for _ in range(300):                         # random byte flips, deletions and insertions
            i = rng.randrange(len(b))
            op = rng.random()
            if op < 0.4:
                b[i] = rng.randrange(256)
            elif op < 0.7:
                del b[i:i + rng.randrange(1, 200)]
            else:
                b[i:i] = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 50)))
        text = b.decode("utf-8", "replace")
        blocks = parse_text(text)
        assert blocks  # still finds reports


def test_report_cut_off_mid_frame_is_invalid():
    cut = report(trace="java.lang.IllegalStateException: x\n\tat com.acme.A.b(A.kt:1)\n\tat com.acme.feed.FeedAdap")
    assert only(cut).invalid_reason == "truncated stack trace"
    single = report(trace="java.lang.ArithmeticException: divide by zero\n\tat net.basalt.f")
    assert only(single).invalid_reason == "truncated stack trace"


def test_frames_without_locations_are_not_mistaken_for_truncation():
    pb = only(report(trace="java.lang.IllegalStateException: x\n\tat com.acme.A.b\n\tat com.acme.C.d"))
    assert pb.is_valid


# ---------------------------------------------------------------- unqualified exception names
HEAD = "=== report r1 ===\ntime: 2026-12-01T10:00:00Z\nrelease: 4.2.0\ndevice: Pixel 8\ncrashed: yes\n"
FRAME = "    at com.example.SyncWorker.run(SyncWorker.kt:45)\n"


@pytest.mark.parametrize("separator", ["\n", ""], ids=["blank-line", "no-blank-line"])
@pytest.mark.parametrize("header,exc_type,message", [
    ("IOException: disk full", "IOException", "disk full"),
    ("IllegalStateException: Invalid state", "IllegalStateException", "Invalid state"),
    ("IllegalStateException", "IllegalStateException", ""),
    ("CheckoutFailure: card declined", "CheckoutFailure", "card declined"),      # custom, unusual suffix
    ("PaymentDeclined: insufficient funds", "PaymentDeclined", "insufficient funds"),  # custom, no suffix
    ("java.lang.IllegalStateException: Invalid state", "java.lang.IllegalStateException", "Invalid state"),
    ("com.shop.CartError", "com.shop.CartError", ""),
], ids=["IOException", "IllegalStateException", "no-message", "custom-Failure", "custom-plain",
        "qualified", "qualified-no-message"])
def test_exception_header_recognised_with_or_without_package(separator, header, exc_type, message):
    r = only(HEAD + separator + header + "\n" + FRAME).report
    assert r is not None
    assert (r.trace.root.type, r.trace.root.message) == (exc_type, message)
    assert r.release == "4.2.0" and r.crashed


def test_unknown_field_is_not_taken_for_an_exception():
    r = only(HEAD.replace("crashed: yes\n", "crashed: yes\nos: Android 14\nBuild: 1234\n")
             + "\nIOException: disk full\n" + FRAME).report
    assert r is not None and r.trace.root.type == "IOException"


def test_known_field_followed_by_trace_stays_a_field():
    """`user: u_1` right before the trace must still be read as the user."""
    r = only(HEAD + "user: u_1\nIOException: disk full\n" + FRAME).report
    assert r.user == "u_1" and r.trace.root.type == "IOException"


# ---------------------------------------------------------------- time zone offsets
@pytest.mark.parametrize("value,expected_utc", [
    ("2026-12-01T10:00:00+05:30", datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc)),
    ("2026-12-01T10:00:00-04:00", datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)),
    ("2026-12-01T10:00:00+14:00", datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)),
    ("2026-12-01T10:00:00-12:00", datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)),
    ("2026-12-01T10:00:00+0530", datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc)),
])
def test_valid_offsets(value, expected_utc):
    assert parse_time(value) == expected_utc


@pytest.mark.parametrize("value", ["2026-12-01T10:00:00+12:99", "2026-12-01T10:00:00+13:60",
                                   "2026-12-01T10:00:00+14:30", "2026-12-01T10:00:00-15:00",
                                   "2026-12-01T10:00:00+99:00"])
def test_invalid_offsets(value):
    assert parse_time(value) is None
