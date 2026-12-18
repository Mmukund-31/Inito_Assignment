"""Read a report file and turn each `=== report <ID> ===` block into a Report or an invalid result.

Design goals:
* Never raise on any input (binary, empty, huge, wrong encoding). Unreadable files raise OSError
  only from `open`, which the caller reports.
* Stream: blocks are yielded one at a time, so memory does not grow with file size.
* Validity follows the spec: header with an ID, `time`, `release`, `device`, `crashed` and a stack
  trace. Duplicate detection needs history, so it lives in the session (see `session.py`).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import IO, Iterable, Iterator

from .model import ParsedBlock, Report
from .trace import parse_frame, parse_trace, split_header, trace_problem

# Lenient header: any number (>=2) of '=', any case/spacing. The ID is whatever sits in between.
HEADER = re.compile(r"^\s*={2,}\s*report\b(?P<id>.*?)={2,}\s*$", re.IGNORECASE)
_FIELD = re.compile(r"^(?P<key>[A-Za-z][\w-]*)\s*:\s*(?P<value>.*)$")
_ISO_TIME = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?"
    r"\s*(Z|[+-]\d{2}(?::?\d{2})?)?$",
    re.IGNORECASE,
)
_TRUE = {"yes", "y", "true", "1"}
_FALSE = {"no", "n", "false", "0"}
_NO_USER = {"", "null", "none", "-", "n/a"}

MAX_BLOCK_LINES = 5000      # a block longer than this is cut (protects memory on garbage input)
MAX_LINE_CHARS = 10_000     # very long lines are truncated for the same reason
REQUIRED_FIELDS = ("time", "release", "device", "crashed")
KNOWN_FIELDS = frozenset(REQUIRED_FIELDS + ("user",))
_EXCEPTION_NAME = re.compile(r"(Exception|Error|Throwable|Failure)$")


def open_text(path: str) -> IO[str]:
    """Open a file as text, guessing UTF-16 from its BOM, otherwise UTF-8 (BOM stripped).
    Undecodable bytes become U+FFFD instead of raising; CRLF/CR become LF."""
    with open(path, "rb") as f:
        head = f.read(4)
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    return open(path, encoding=encoding, errors="replace", newline=None)


def iter_blocks(lines: Iterable[str]) -> Iterator[tuple[str, list[str]]]:
    """Group lines into (header_id, body_lines). Text before the first header is ignored."""
    current_id: str | None = None
    body: list[str] = []
    for line in lines:
        line = line.rstrip("\n").replace("\x00", "")
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS]
        m = HEADER.match(line)
        if m:
            if current_id is not None:
                yield current_id, body
            current_id, body = m.group("id").strip(), []
        elif current_id is not None and len(body) < MAX_BLOCK_LINES:
            body.append(line)
    if current_id is not None:
        yield current_id, body


def parse_time(value: str) -> datetime | None:
    """Parse an ISO-8601 timestamp into aware UTC. Naive times are assumed to be UTC.
    Returns None for anything that is not a real calendar time (e.g. `yesterday`, month 13)."""
    m = _ISO_TIME.match(value.strip())
    if not m:
        return None
    year, month, day, hour, minute, second, frac, tz = m.groups()
    try:
        micro = int((frac or "0")[:6].ljust(6, "0"))
        dt = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0), micro)
        offset = timedelta(0)
        if tz and tz.upper() != "Z":
            sign = -1 if tz[0] == "-" else 1
            digits = tz[1:].replace(":", "")
            tz_hours, tz_minutes = int(digits[:2]), int(digits[2:4] or 0)
            # Validate each part: `+12:99` or `+13:60` is not a time zone even though the total
            # (13h39m, 14h) would be in range. Real offsets span -12:00..+14:00; we accept up to ±14:00.
            if tz_minutes > 59 or tz_hours > 14 or (tz_hours == 14 and tz_minutes > 0):
                return None
            offset = sign * timedelta(hours=tz_hours, minutes=tz_minutes)
        return (dt - offset).replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def _starts_trace(body: list[str], i: int) -> bool:
    """Does line i (in the field section) begin the stack trace rather than being a `key: value` field?

    `IllegalStateException: Invalid state` has the same shape as a field, so a line counts as an
    exception header when its key is not a known field and any of these hold: the type is dotted
    (`java.io.IOException`), it is named like an exception (`...Exception`, `...Error`, `...Throwable`,
    `...Failure`), or the next non-blank line is an `at` frame. Unknown fields (`os: Android 14`)
    therefore stay fields."""
    line = body[i].strip()
    if parse_frame(line):
        return True
    m = _FIELD.match(line)
    if m and m.group("key").lower() in KNOWN_FIELDS:
        return False
    parts = split_header(line)
    if parts is None:
        return False
    exc_type = parts[0]
    if "." in exc_type or _EXCEPTION_NAME.search(exc_type):
        return True
    nxt = next((l.strip() for l in body[i + 1:] if l.strip()), "")
    return parse_frame(nxt) is not None or nxt.startswith("Caused by:")


def _split_fields(body: list[str]) -> tuple[dict[str, str], list[str]]:
    """Split a block body into header fields and trace lines.

    Fields run from the top until the first blank line, or until a line that starts the trace
    (tolerates a missing blank separator; see `_starts_trace`).
    The first occurrence of a field wins; unknown fields are kept but ignored.
    """
    fields: dict[str, str] = {}
    i = 0
    while i < len(body) and not body[i].strip():   # tolerate blank lines right after the header
        i += 1
    while i < len(body) and body[i].strip():
        line = body[i].strip()
        if _starts_trace(body, i):
            break
        m = _FIELD.match(line)
        if m:
            fields.setdefault(m.group("key").lower(), m.group("value").strip())
        i += 1                                     # garbled field lines (e.g. truncated `de`) are skipped
    return fields, body[i:]


def parse_block(report_id: str, body: list[str]) -> ParsedBlock:
    """Validate one block. Returns a ParsedBlock with a Report, or with the first reason it is invalid."""
    def invalid(reason: str) -> ParsedBlock:
        return ParsedBlock(report=None, raw_id=report_id, invalid_reason=reason)

    if not report_id or any(c.isspace() for c in report_id):
        return invalid("missing or malformed report id")
    fields, trace_lines = _split_fields(body)
    for name in REQUIRED_FIELDS:
        if not fields.get(name):
            return invalid(f"missing {name}")
    time = parse_time(fields["time"])
    if time is None:
        return invalid("unparseable time")
    crashed_raw = fields["crashed"].lower()
    if crashed_raw not in _TRUE | _FALSE:
        return invalid("bad crashed value")
    trace = parse_trace(trace_lines)
    problem = trace_problem(trace)
    if problem:
        return invalid(problem)
    user = fields.get("user", "")
    report = Report(
        id=report_id,
        time=time,
        release=fields["release"],
        device=fields["device"],
        crashed=crashed_raw in _TRUE,
        user=None if user.lower() in _NO_USER else user,
        trace_text="\n".join(l for l in trace_lines).strip("\n"),
        trace=trace,
    )
    return ParsedBlock(report=report, raw_id=report_id)


def parse_lines(lines: Iterable[str]) -> Iterator[ParsedBlock]:
    for report_id, body in iter_blocks(lines):
        yield parse_block(report_id, body)


def parse_file(path: str) -> Iterator[ParsedBlock]:
    """Stream ParsedBlocks from a file. May raise OSError if the file cannot be opened."""
    with open_text(path) as f:
        yield from parse_lines(f)


VALID, DUPLICATE, INVALID = "valid", "duplicate", "invalid"


def classify(blocks: Iterable[ParsedBlock], is_seen, mark_seen) -> Iterator[tuple[str, ParsedBlock]]:
    """Label each block valid / duplicate / invalid.

    Only a *valid* report claims its ID. This matters on the real data: a truncated (invalid)
    copy of a report often appears before the complete copy with the same ID, and the complete
    copy must not be thrown away as a duplicate. `is_seen`/`mark_seen` abstract the ID store
    (a set in memory, or the database).
    """
    for pb in blocks:
        if not pb.is_valid:
            yield INVALID, pb
        elif is_seen(pb.report.id):
            yield DUPLICATE, pb
        else:
            mark_seen(pb.report.id)
            yield VALID, pb


def parse_text(text: str) -> list[ParsedBlock]:
    """Convenience for tests and tools."""
    return list(parse_lines(text.splitlines()))
