"""Parse the text of a JVM-style stack trace into an exception chain.

Handles: `Caused by:` chains, `Suppressed:` blocks (kept apart: they are not the cause),
multi-line exception messages, `... N more`, Java 9 module prefixes (`java.base/...`),
and locations like `(Foo.kt:12)`, `(Foo.kt)`, `(Native Method)`, `(Unknown Source)`.
Never raises: unrecognised lines are ignored.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .model import ExceptionLink, Frame, Trace

# `at [module/]package.Class.method(Location)`. The location is optional.
_FRAME = re.compile(
    r"^at\s+(?:[\w.$@-]+/)?(?P<sym>[^\s(]+)\s*(?:\((?P<loc>[^)]*)\)?)?\s*$"
)
_LOCATION = re.compile(r"^(?P<file>[^:]+?)(?::(?P<line>\d+))?$")
_MORE = re.compile(r"^\.\.\.\s*(?P<n>\d+)\s+(more|common frames omitted)\b", re.I)
# An exception header: a (dotted) Java identifier, optionally followed by `: message`.
_EXC_HEADER = re.compile(r"^(?P<type>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*(?::\s?(?P<msg>.*))?$")

UNKNOWN_TYPE = "<unknown>"


@lru_cache(maxsize=1 << 16)      # the same frame lines repeat across thousands of reports
def parse_frame(stripped_line: str) -> Frame | None:
    """Parse one stripped line; return a Frame if it is an `at ...` line. Frames are immutable,
    so cached results can be shared."""
    m = _FRAME.match(stripped_line)
    if not m:
        return None
    file = line = None
    loc = (m.group("loc") or "").strip()
    lm = _LOCATION.match(loc) if loc else None
    if lm and lm.group("file") not in ("Native Method", "Unknown Source"):
        file = lm.group("file")
        line = int(lm.group("line")) if lm.group("line") else None
    return Frame(symbol=m.group("sym"), file=file, line=line)


def split_header(text: str) -> tuple[str, str] | None:
    """`java.lang.Foo: msg` -> ("java.lang.Foo", "msg"). None if not an exception header."""
    m = _EXC_HEADER.match(text.strip())
    if not m:
        return None
    return m.group("type"), (m.group("msg") or "").strip()


def is_exception_header(text: str) -> bool:
    return split_header(text) is not None


def _new_link(text: str, kind: str) -> ExceptionLink:
    parts = split_header(text)
    if parts is None:  # header we cannot read: keep the text as message so nothing is lost
        return ExceptionLink(type=UNKNOWN_TYPE, message=text.strip(), kind=kind)
    return ExceptionLink(type=parts[0], message=parts[1], kind=kind)


def parse_trace(lines: list[str]) -> Trace:
    """Build a Trace from raw trace lines (indentation preserved, blank lines allowed)."""
    chain: list[ExceptionLink] = []
    suppressed: list[ExceptionLink] = []
    current: ExceptionLink | None = None
    base_indent: int | None = None   # indentation of the first line; deeper = nested (suppressed) block
    in_suppressed = False

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        indent = len(raw) - len(raw.lstrip())
        if base_indent is None:
            base_indent = indent

        frame = parse_frame(stripped)
        if frame is not None:
            if current is None:  # frames without any exception line
                current = ExceptionLink(type=UNKNOWN_TYPE)
                chain.append(current)
            current.frames.append(frame)
            continue
        more = _MORE.match(stripped)
        if more:
            if current is not None:
                current.omitted = int(more.group("n"))
            continue

        if stripped.startswith("Suppressed:"):
            current = _new_link(stripped[len("Suppressed:"):], "suppressed")
            suppressed.append(current)
            in_suppressed = True
        elif stripped.startswith("Caused by:"):
            # A `Caused by` indented deeper than the trace belongs to a suppressed exception.
            nested = in_suppressed and indent > base_indent
            current = _new_link(stripped[len("Caused by:"):], "suppressed" if nested else "cause")
            (suppressed if nested else chain).append(current)
            in_suppressed = nested
        elif current is None:
            current = _new_link(stripped, "top")
            chain.append(current)
        elif not current.frames:
            # Text after the exception line and before its first frame = message continuation.
            current.message = f"{current.message}\n{stripped}" if current.message else stripped
        # else: stray text after frames (garbage); ignored on purpose.

    return Trace(chain=chain, suppressed=suppressed, cut_off=_ends_mid_frame(lines))


def _ends_mid_frame(lines: list[str]) -> bool:
    """True when the text stops in the middle of a frame line (`at com.app.feed.FeedAdap`): the report
    was cut off. Judged against the other frames: if they show a complete `(...)` location, or this is
    the only frame, a last frame without one is a fragment."""
    frame_lines = [l.strip() for l in lines if l.strip().startswith("at ")]
    last_line = next((l.strip() for l in reversed(lines) if l.strip()), "")
    if not last_line.startswith("at ") or last_line.endswith(")"):
        return False
    return len(frame_lines) == 1 or any(l.endswith(")") for l in frame_lines[:-1])


def full_frames(chain: list[ExceptionLink]) -> list[list[Frame]]:
    """Each link's complete stack. In Java output a cause lists only its own frames and ends with
    `... N more`, meaning its stack continues with the last N frames of the enclosing exception."""
    result: list[list[Frame]] = []
    for i, link in enumerate(chain):
        frames = list(link.frames)
        if link.omitted and i > 0:
            frames += result[i - 1][-link.omitted:]
        result.append(frames)
    return result


def trace_problem(trace: Trace) -> str | None:
    """Why this trace is not a usable stack trace, or None if it is fine."""
    if not trace.chain:
        return "missing stack trace"
    if trace.chain[0].type == UNKNOWN_TYPE:
        return "trace has no exception line"
    if trace.all_frames_count() == 0:
        return "trace has no frames"
    if trace.cut_off:
        return "truncated stack trace"
    return None
