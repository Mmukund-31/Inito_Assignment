"""Order issues by how much they hurt people *right now* (the latest processed file).

importance = distinct users affected in the latest file x severity weight
             severity weight: 1.0 for crashes (crashed: yes), 0.5 for caught errors (crashed: no)

Why users, not reports: one device stuck in a crash loop can send hundreds of reports (on the sample
data, one widget crash sends 886 reports from 2 users in week 4); counting people measures reach.
Why the latest file, not all time: an issue that was big a month ago but is fading should not outrank
one that is hurting people this week; cumulative numbers are still shown.
Why weight crashes higher: a crash loses the user's screen and work; a caught error is degraded
behaviour (a failed sync, a missing thumbnail), still worth fixing, but a caught error must reach
twice as many people to rank equal with a crash.

Ties: more reports in the latest file, then more users overall, then the older issue ID.
Quiet issues (no reports in the latest file) come last, ordered by users overall.
"""
from __future__ import annotations

from .tracker import QUIET, Issue

CRASH_WEIGHT = 1.0
CAUGHT_WEIGHT = 0.5


def importance(issue: Issue, current: int) -> float:
    return issue.current_users(current) * (CRASH_WEIGHT if issue.fatal else CAUGHT_WEIGHT)


def rank(issues: list[Issue], current: int) -> list[Issue]:
    def key(i: Issue):
        quiet = i.status(current) == QUIET
        return (quiet, -importance(i, current), -i.current_reports(current), -len(i.users), i.id)
    return sorted(issues, key=key)
