"""Plain data classes shared by all modules. No behaviour beyond tiny helpers."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Frame:
    """One `at ...` line of a stack trace.

    `symbol` is the fully qualified `package.Class.method` (with any Java 9 module prefix removed);
    `file`/`line` come from the `(File.kt:123)` location, when present.
    """
    symbol: str
    file: str | None = None
    line: int | None = None

    @property
    def class_name(self) -> str:
        """`com.app.Foo$Bar.baz` -> `com.app.Foo$Bar`."""
        return self.symbol.rsplit(".", 1)[0] if "." in self.symbol else self.symbol

    @property
    def method(self) -> str:
        return self.symbol.rsplit(".", 1)[-1]


@dataclass
class ExceptionLink:
    """One exception in a chain: the top-level one, a `Caused by:` or a `Suppressed:`."""
    type: str                      # e.g. java.lang.IllegalStateException
    message: str = ""              # may span several lines (joined with "\n")
    frames: list[Frame] = field(default_factory=list)
    kind: str = "top"              # "top" | "cause" | "suppressed"
    omitted: int = 0               # `... N more`: the last N frames are shared with the enclosing exception

    @property
    def short_type(self) -> str:
        return self.type.rsplit(".", 1)[-1]


@dataclass
class Trace:
    """A parsed stack trace. `chain` is top-level exception followed by its causes (outermost first);
    suppressed exceptions are kept separately because they are not the cause of the failure."""
    chain: list[ExceptionLink]
    suppressed: list[ExceptionLink] = field(default_factory=list)
    cut_off: bool = False          # text ends in the middle of a frame line (report truncated)

    @property
    def root(self) -> ExceptionLink:
        """Innermost cause: the exception that actually started the failure."""
        return self.chain[-1]

    def all_frames_count(self) -> int:
        return sum(len(l.frames) for l in self.chain)


@dataclass
class Report:
    """A valid crash report."""
    id: str
    time: datetime                 # always timezone-aware UTC
    release: str
    device: str
    crashed: bool
    user: str | None               # None when missing or empty
    trace_text: str                # original trace text, for display
    trace: Trace


@dataclass
class ParsedBlock:
    """Result of parsing one `=== report ... ===` block: either a Report or the reason it is invalid."""
    report: Report | None
    raw_id: str                    # ID from the header, may be "" for malformed headers
    invalid_reason: str | None = None

    @property
    def is_valid(self) -> bool:
        return self.report is not None
