"""One processing session: load files in order, keep state between them, reset.

`Session.load(path)` does, for one weekly file:
1. stream + parse every block; classify valid / duplicate / invalid (only valid reports claim an ID);
2. learn the app's package prefixes from the first file that has valid reports (then keep them,
   so signatures stay stable across files);
3. group the file's valid reports by exact signature (order of reports does not matter);
4. hand the groups to the tracker, which matches them to existing issues or creates new ones.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .appframes import infer_app_prefixes
from .fingerprint import DEFAULT_CONFIG, GroupingConfig, extract_features
from .model import Report
from .parser import DUPLICATE, INVALID, VALID, classify, parse_file
from .store import Store
from .tracker import Assignment, Group, IssueTracker, ReportRef


@dataclass
class FileSummary:
    name: str
    index: int = -1                     # 0-based file index, -1 when skipped
    added: int = 0
    duplicates: int = 0
    invalid: int = 0
    invalid_reasons: Counter = field(default_factory=Counter)
    new_issues: list[str] = field(default_factory=list)
    fuzzy_matches: list[tuple[str, str, str]] = field(default_factory=list)   # (issue, rule, signature)
    skipped: str | None = None          # why the file was not processed


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Grouper:
    """Groups one file's valid reports by exact signature while they stream past.

    Memory per report is one small ReportRef; the parsed trace is dropped right after its signature
    is computed, and only the first report of each signature is kept whole (as the issue's example).
    Until the app's package prefixes are known, up to PREFIX_SAMPLE reports are buffered so the
    prefixes can be inferred from them first (the inference needs to see many reports at once).
    """
    PREFIX_SAMPLE = 10_000

    def __init__(self, file_index: int, prefixes: tuple[str, ...] | None,
                 config: GroupingConfig = DEFAULT_CONFIG) -> None:
        self.file_index = file_index
        self.prefixes = prefixes                     # used for this file; None = not known yet
        self.learned: tuple[str, ...] | None = None  # set when this file taught us the prefixes
        self.config = config
        self.groups: dict[str, Group] = {}
        self._pending: list[Report] = []
        self._strings: dict[str, str] = {}          # share repeated user/release/device strings

    def _intern(self, s: str | None) -> str | None:
        return None if s is None else self._strings.setdefault(s, s)

    def add(self, r: Report) -> None:
        if self.prefixes is None:
            self._pending.append(r)
            if len(self._pending) >= self.PREFIX_SAMPLE:
                self._flush_pending()
            return
        f = extract_features(r, self.prefixes, self.config)
        sig = f.signature(self.config)
        group = self.groups.get(sig)
        if group is None:
            group = self.groups[sig] = Group(sig, f, r, [])
        group.reports.append(ReportRef(r.id, r.time, self._intern(r.release), self._intern(r.user),
                                       self._intern(r.device), self.file_index))

    def _flush_pending(self) -> None:
        pending, self._pending = self._pending, []
        inferred = infer_app_prefixes(pending)
        self.learned = inferred or None        # nothing learned (no app frames at all): retry next file
        self.prefixes = inferred
        for r in pending:
            self.add(r)

    def finish(self) -> list[Group]:
        if self._pending:
            self._flush_pending()
        return list(self.groups.values())


class Session:
    """State across files. With a `store`, state is restored from it on start and every processed
    file is appended to it, so a later run continues where the last one stopped."""

    def __init__(self, config: GroupingConfig = DEFAULT_CONFIG, store: Store | None = None) -> None:
        self.config = config
        self.store = store
        self._clear_memory()
        if store is not None:
            self.files, self.seen_ids, self.app_prefixes = store.restore(self.tracker)

    def _clear_memory(self) -> None:
        self.tracker = IssueTracker(self.config)
        self.seen_ids: set[str] = set()
        self.app_prefixes: tuple[str, ...] | None = None
        self.files: list[tuple[str, str]] = []          # (name, sha256) in processing order

    def reset(self) -> None:
        """Forget everything, including the stored state."""
        self._clear_memory()
        if self.store is not None:
            self.store.clear()

    @property
    def current(self) -> int:
        return self.tracker.current

    def load(self, path: str, force: bool = False) -> FileSummary:
        name = Path(path).name
        sha = file_sha256(path)                          # raises OSError for unreadable paths
        if not force and any(s == sha for _, s in self.files):
            return FileSummary(name, skipped="identical content was already loaded (use --force to load it again)")

        # Nothing in the session changes until the whole file has been read: IDs claimed by this file
        # are collected apart and committed at the end, so a failed or interrupted load (bad disk,
        # Ctrl-C) leaves the state exactly as it was and the file can simply be loaded again.
        summary = FileSummary(name)
        grouper = Grouper(self.tracker.file_count, self.app_prefixes, self.config)
        claimed: set[str] = set()
        is_seen = lambda rid: rid in self.seen_ids or rid in claimed      # noqa: E731
        for status, pb in classify(parse_file(path), is_seen, claimed.add):
            if status == VALID:
                summary.added += 1
                grouper.add(pb.report)
            elif status == DUPLICATE:
                summary.duplicates += 1
            elif status == INVALID:
                summary.invalid += 1
                summary.invalid_reasons[pb.invalid_reason] += 1
        groups = grouper.finish()

        # Commit: from here on only in-memory updates, then one database transaction.
        if self.app_prefixes is None:
            self.app_prefixes = grouper.learned        # learned once, then fixed for stable signatures
        self.seen_ids |= claimed
        assignments = self.tracker.ingest(groups)
        summary.index = self.tracker.current
        self.files.append((name, sha))
        self._summarise(summary, assignments)
        if self.store is not None:
            try:
                self._persist(name, sha, assignments)
            except BaseException:
                self._reload()                         # the transaction rolled back: match memory to it
                raise
        return summary

    def _reload(self) -> None:
        """Rebuild memory from the store (used when saving a file failed)."""
        self._clear_memory()
        self.files, self.seen_ids, self.app_prefixes = self.store.restore(self.tracker)

    def _persist(self, name: str, sha: str, assignments: list[Assignment]) -> None:
        new_issues = [self.tracker.issues[a.issue_id] for a in assignments if a.how == "new"]
        new_signatures = [(a.group.signature, a.issue_id, a.group.features) for a in assignments if a.how != "exact"]
        refs = [(a.issue_id, r) for a in assignments for r in sorted(a.group.reports, key=lambda r: (r.time, r.id))]
        self.store.save_file(self.tracker.current, name, sha, self.app_prefixes, new_issues, new_signatures, refs)

    @staticmethod
    def _summarise(summary: FileSummary, assignments: list[Assignment]) -> None:
        for a in assignments:
            if a.how == "new" and a.issue_id not in summary.new_issues:
                summary.new_issues.append(a.issue_id)
            elif a.how not in ("new", "exact"):
                summary.fuzzy_matches.append((a.issue_id, a.how, a.group.signature))


def group_reports(reports: list[Report], config: GroupingConfig = DEFAULT_CONFIG) -> list[str]:
    """Evaluation helper: group a list of reports as if they were one file; returns issue IDs."""
    tracker = IssueTracker(config)
    grouper = Grouper(0, infer_app_prefixes(reports), config)
    for r in reports:
        grouper.add(r)
    groups = grouper.finish()
    issue_of: dict[str, str] = {}
    for a in tracker.ingest(groups):
        for r in a.group.reports:
            issue_of[r.id] = a.issue_id
    by_index: dict[int, str] = {}
    for i, r in enumerate(reports):
        by_index[i] = issue_of[r.id]
    return [by_index[i] for i in range(len(reports))]
