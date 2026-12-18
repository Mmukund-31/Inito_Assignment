"""Text rendering for the terminal. Pure functions: data in, string out (easy to test)."""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from datetime import datetime

from .ranking import importance, rank
from .session import FileSummary, Session
from .tracker import BACK, NEW, ONGOING, QUIET, Issue

_COLORS = {NEW: "\033[1;31m", BACK: "\033[1;35m", ONGOING: "\033[33m", QUIET: "\033[2m",
           "bold": "\033[1m", "dim": "\033[2m", "reset": "\033[0m"}


def use_color() -> bool:
    return sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(text: str, style: str, color: bool) -> str:
    return f"{_COLORS[style]}{text}{_COLORS['reset']}" if color and style in _COLORS else text


def fmt_time(t: datetime | None) -> str:
    return t.strftime("%Y-%m-%d %H:%MZ") if t else "-"


def _version_key(release: str):
    """Sort `4.10.0` after `4.9.0`; non-numeric parts sort as text."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.\-+]", release)]


def releases_text(releases: Counter, limit: int = 6) -> str:
    ordered = sorted(releases, key=_version_key)
    text = ", ".join(ordered[:limit])
    return text + (f" (+{len(ordered) - limit} more)" if len(ordered) > limit else "")


# ------------------------------------------------------------------ file summary

def summary_text(summary: FileSummary, session: Session, color: bool = False) -> str:
    if summary.skipped:
        return paint(f"Skipped {summary.name}: {summary.skipped}", "bold", color)
    t = session.tracker
    statuses = Counter(i.status(t.current) for i in t.issues.values())
    lines = [
        paint(f"== Processed {summary.name} (file #{summary.index + 1}) ==", "bold", color),
        f"  reports added to issues: {summary.added}    duplicates: {summary.duplicates}    invalid: {summary.invalid}",
    ]
    if summary.invalid_reasons:
        reasons = ", ".join(f"{r} {n}" for r, n in summary.invalid_reasons.most_common())
        lines.append(f"  invalid because: {reasons}")
    lines.append(f"  issues: {len(t.issues)} in total - {statuses[NEW]} new, {statuses[ONGOING]} ongoing, "
                 f"{statuses[BACK]} back, {statuses[QUIET]} quiet")
    if summary.fuzzy_matches:
        seen = []
        for issue_id, rule, _ in summary.fuzzy_matches:
            label = f"{issue_id} ({rule.split(' ', 1)[1]})"
            if label not in seen:
                seen.append(label)
        lines.append(f"  changed code matched to existing issues: {', '.join(seen)}")
    return "\n".join(lines)


# ------------------------------------------------------------------ issue list

def issues_text(session: Session, top: int | None = None, color: bool = False,
                status: str | None = None) -> str:
    """Ranked issue list. `status` keeps only issues with that status; `#` stays the overall rank."""
    t = session.tracker
    if not t.issues:
        return "No issues yet. Use `load <file>` to process a weekly file."
    cur = t.current
    ranked = list(enumerate(rank(list(t.issues.values()), cur), 1))
    if status is not None:
        ranked = [(n, i) for n, i in ranked if i.status(cur) == status]
    shown = ranked if top is None else ranked[:top]
    header = (f"{'#':>3}  {'ID':9} {'STATUS':8} {'KIND':6} {'USERS NOW':>9} {'REPORTS NOW':>11}  "
              f"{'USERS':>6} {'REPORTS':>7}  {'FIRST SEEN':17} {'LAST SEEN':17} RELEASES")
    title = f"Issues after file #{cur + 1}" + (f" with status `{status}`" if status else "")
    lines = [paint(f"{title}, most important first "
                   f"(people affected in this file; crashes count double)", "bold", color),
             paint(header, "dim", color)]
    if not shown:
        lines.append("  (none)")
    for n, i in shown:
        status = i.status(cur)
        lines.append(
            f"{n:>3}  {i.id:9} {paint(f'{status:8}', status, color)} {'crash' if i.fatal else 'caught':6} "
            f"{i.current_users(cur):>9} {i.current_reports(cur):>11}  {len(i.users):>6} {i.report_count:>7}  "
            f"{fmt_time(i.first_seen):17} {fmt_time(i.last_seen):17} {releases_text(i.releases, 4)}")
        lines.append(f"     {paint(i.title, 'bold', color)}")
    if top is not None and len(ranked) > top:
        lines.append(f"... {len(ranked) - top} more issues (`issues --all` shows every issue)")
    lines.append(paint("Details and example stack trace: `show <ID>`    all reports of an issue: `reports <ID>`",
                       "dim", color))
    return "\n".join(lines)


# ------------------------------------------------------------------ issue details

def issue_text(session: Session, issue: Issue, color: bool = False, trace_lines: int = 25) -> str:
    cur = session.tracker.current
    status = issue.status(cur)
    weeks = ", ".join(f"#{i + 1}" for i in sorted(issue.files))
    per_file = ", ".join(f"#{i + 1}: {issue.file_reports[i]} reports / {len(issue.file_users.get(i, ()))} users"
                         for i in sorted(issue.files))
    trace = issue.example_trace.splitlines()
    shown_trace = trace[:trace_lines] + ([f"    ... {len(trace) - trace_lines} more lines"] if len(trace) > trace_lines else [])
    lines = [
        paint(f"{issue.id}  {issue.title}", "bold", color),
        f"  status:        {paint(status, status, color)} (after file #{cur + 1}); seen in files {weeks}",
        f"  kind:          {'crash (crashed: yes)' if issue.fatal else 'caught error (crashed: no)'}",
        f"  importance:    {importance(issue, cur):g} (users in latest file x {'1.0' if issue.fatal else '0.5'})",
        f"  reports:       {issue.report_count} total; {per_file}",
        f"  users:         {len(issue.users)} distinct (reports without a user ID count only as reports)",
        f"  first seen:    {fmt_time(issue.first_seen)}",
        f"  last seen:     {fmt_time(issue.last_seen)}",
        f"  releases:      " + ", ".join(f"{r} ({issue.releases[r]})" for r in sorted(issue.releases, key=_version_key)),
        f"  signatures:    {len(issue.signatures)} (how reports were matched to this issue)",
    ]
    lines += [f"    - {s}" for s in issue.signatures[:5]]
    if len(issue.signatures) > 5:
        lines.append(f"    ... {len(issue.signatures) - 5} more")
    lines += [f"  example report: {issue.example_report_id}", "", *("    " + l for l in shown_trace), "",
              paint(f"All reports: `reports {issue.id}`", "dim", color)]
    return "\n".join(lines)


def reports_text(issue: Issue, limit: int | None = None) -> str:
    refs = sorted(issue.reports, key=lambda r: (r.time, r.id))
    shown = refs if limit is None else refs[:limit]
    lines = [f"{issue.id}: {len(refs)} reports (oldest first)",
             f"{'REPORT':14} {'TIME':17} {'FILE':>4}  {'RELEASE':8} {'USER':9} DEVICE"]
    for r in shown:
        lines.append(f"{r.id:14} {fmt_time(r.time):17} {'#' + str(r.file_index + 1):>4}  {r.release:8} "
                     f"{r.user or '-':9} {r.device}")
    if limit is not None and len(refs) > limit:
        lines.append(f"... {len(refs) - limit} more (`reports {issue.id} --all`)")
    return "\n".join(lines)


def files_text(session: Session) -> str:
    if not session.files:
        return "No files processed yet."
    return "\n".join(f"#{n}  {name}  (sha256 {sha[:12]})" for n, (name, sha) in enumerate(session.files, 1))
