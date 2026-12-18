"""Issues, their identity across files, lifecycle status and cumulative statistics.

Identity rules:
* An issue gets a sequential ID (ISS-0001, ISS-0002, ...) when it is created. IDs never change and are
  never reused or merged retroactively: once a developer has seen ISS-0007 it keeps meaning the same thing.
* Each issue keeps every signature that was ever attached to it (its aliases), so reports from any
  earlier release keep matching exactly.
* New groups are processed largest first (ties by signature text), so the result does not depend
  on the order of reports inside a file.

Status (spec, section 4) is derived from the set of file indexes in which the issue had valid,
non-duplicate reports, relative to the latest processed file.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .fingerprint import DEFAULT_CONFIG, Features, GroupingConfig, is_delegating
from .matcher import Matcher
from .model import Report

NEW, ONGOING, BACK, QUIET = "new", "ongoing", "back", "quiet"


@dataclass(frozen=True, slots=True)
class ReportRef:
    """What we keep about each grouped report (enough to list it; the full trace is not kept,
    so memory per report stays small: see EXPERIMENTS.md, Phase 8)."""
    id: str
    time: datetime
    release: str
    user: str | None
    device: str
    file_index: int


@dataclass
class Issue:
    id: str
    title: str
    fatal: bool
    example_trace: str
    example_report_id: str
    signatures: list[str] = field(default_factory=list)
    files: set[int] = field(default_factory=set)            # indexes of files with reports
    report_count: int = 0
    users: set[str] = field(default_factory=set)
    releases: Counter = field(default_factory=Counter)      # release -> report count
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    file_reports: dict[int, int] = field(default_factory=dict)
    file_users: dict[int, set[str]] = field(default_factory=dict)
    reports: list[ReportRef] = field(default_factory=list)

    def status(self, current: int) -> str:
        """`current` is the index of the latest processed file (0-based)."""
        if current not in self.files:
            return QUIET
        if not any(i < current for i in self.files):
            return NEW
        return ONGOING if current - 1 in self.files else BACK

    def add_report(self, r: ReportRef) -> None:
        file_index = r.file_index
        self.report_count += 1
        self.files.add(file_index)
        self.file_reports[file_index] = self.file_reports.get(file_index, 0) + 1
        if r.user:                                            # no user ID: counts as a report only
            self.users.add(r.user)
            self.file_users.setdefault(file_index, set()).add(r.user)
        self.releases[r.release] += 1
        self.first_seen = r.time if self.first_seen is None or r.time < self.first_seen else self.first_seen
        self.last_seen = r.time if self.last_seen is None or r.time > self.last_seen else self.last_seen
        self.reports.append(r)

    def current_users(self, current: int) -> int:
        return len(self.file_users.get(current, ()))

    def current_reports(self, current: int) -> int:
        return self.file_reports.get(current, 0)


def make_title(f: Features, root_type: str) -> str:
    """`IllegalArgumentException in MoodChart.drawAverage: Cannot round NaN value.`"""
    short = root_type.rsplit(".", 1)[-1]
    if f.has_app_frames:
        cls, method = f.frames[0]
        where = f"{cls}.{method}"
        if is_delegating(f.frames[0]) and len(f.units) > 1:
            caller = next((c, m) for c, m in f.frames if c != cls)
            where += f" (via {caller[0]}.{caller[1]})"
    elif f.fallback:
        where = "{}.{}".format(*f.fallback[0])
    else:
        where = "unknown location"
    title = f"{short} in {where}"
    if f.template:
        title += f": {f.template}"
    return title if len(title) <= 140 else title[:137] + "..."


@dataclass
class Group:
    """Reports of one file that share an exact signature. Only the first report is kept in full
    (as the issue's example); the rest are compact references."""
    signature: str
    features: Features
    example: Report
    reports: list[ReportRef]


@dataclass
class Assignment:
    group: Group
    issue_id: str
    how: str          # "exact", "new", or the fuzzy rule name


class IssueTracker:
    def __init__(self, config: GroupingConfig = DEFAULT_CONFIG) -> None:
        self.issues: dict[str, Issue] = {}
        self.matcher = Matcher(config, releases_of=lambda issue_id: self.issues[issue_id].releases)
        self.file_count = 0                       # number of files processed so far

    @property
    def current(self) -> int:
        return self.file_count - 1

    def _new_issue(self, g: Group) -> Issue:
        issue_id = f"ISS-{len(self.issues) + 1:04d}"
        example = g.example
        issue = Issue(id=issue_id, title=make_title(g.features, g.features.root_type),
                      fatal=g.features.fatal, example_trace=example.trace_text,
                      example_report_id=example.id)
        self.issues[issue_id] = issue
        return issue

    def ingest(self, groups: list[Group]) -> list[Assignment]:
        """Attach one file's groups to issues (existing or new) and advance the file counter.
        Every processed file counts as a week, even if it has no valid reports."""
        file_index = self.file_count
        self.file_count += 1
        assignments = []
        for g in sorted(groups, key=lambda g: (-len(g.reports), g.signature)):
            issue_id = self.matcher.exact(g.signature)
            how = "exact"
            if issue_id is None:
                candidate = self.matcher.fuzzy(g.features, {r.release for r in g.reports})
                if candidate:
                    issue_id, how = candidate.issue_id, candidate.rule
                else:
                    issue_id, how = self._new_issue(g).id, "new"
                self.matcher.add(issue_id, g.signature, g.features)
                self.issues[issue_id].signatures.append(g.signature)
            issue = self.issues[issue_id]
            for r in sorted(g.reports, key=lambda r: (r.time, r.id)):
                assert r.file_index == file_index, "groups must be built for the next file index"
                issue.add_report(r)
            assignments.append(Assignment(g, issue_id, how))
        return assignments
