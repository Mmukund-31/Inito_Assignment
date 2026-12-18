"""Find the existing issue for a group of reports whose exact signature has not been seen before.

Exact signatures cover most cases (line shifts, wrappers, moved packages, varying values). This
module handles what changes the signature on purpose: a new release renames the throw-site class or
method, or the developer changes the exception type or rewords the message.

Four rules, all deliberately conservative (a wrong merge hides a bug; a split only duplicates it),
all requiring the same fatal flag:

R1 "renamed throw site": same root type and template; the throw-site class or method has a *similar*
   name (shared rare name tokens, e.g. DraftStore -> DraftRepository) and the direct caller is the
   *same* class. When the top frame is only an accessor, the caller is identity and must match exactly.
R2 "same call path, new exception": both exceptions thrown by app code itself, and the whole normalised
   app call path (>= 2 frames) is identical. Covers `!!` -> `requireNotNull` (NullPointerException ->
   IllegalArgumentException) and reworded messages.
R3 "variant message": everything in the signature equal except a few plain words of the message that
   no placeholder rule recognised (`Unknown mood: sad` vs `Unknown mood: happy`).
R4 "delegation changed": same throw-site class and caller, but a rename crossed the accessor rule
   (`validateRoute` -> `checkRoute`), which changes how deep the signature looks.

A candidate is accepted only if its score beats the runner-up by MARGIN; otherwise the group becomes a
new issue (ambiguous evidence is not enough to merge).

R1 is also refused when the new signature and the candidate issue already have reports from a common
release: one build cannot contain both the old and the new name of a renamed class, so two similar
class names that coexist in a release are different code (`ProfileLoader` vs `ProfileSaver`). R4 is
exempt: its throw-site class is the same, and one renamed method can coexist with the class's other
throw sites in one build.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Callable, Collection

from .fingerprint import DEFAULT_CONFIG, Features, GroupingConfig, is_delegating
from .normalize import name_tokens

RENAME_MIN_SIMILARITY = 0.2   # throw-site class/method names must share at least this much (IDF-weighted)
CONTEXT_UNITS = 3             # callers compared below the throw site
MARGIN = 0.1                  # best candidate must beat the runner-up by this much
MIN_PATH_FRAMES = 2           # R2 needs at least this many identical app frames
RENAME_RULES = ("R1 renamed throw site",)   # rules that link two *different* throw-site classes


def units_with_methods(f: Features) -> list[tuple[str, frozenset[str]]]:
    """Collapse consecutive frames of the same class: [(class, {methods}), ...]."""
    out: list[tuple[str, set[str]]] = []
    for cls, method in f.frames:
        if out and out[-1][0] == cls:
            out[-1][1].add(method)
        else:
            out.append((cls, {method}))
    return [(c, frozenset(m)) for c, m in out]


class NameSimilarity:
    """IDF-weighted token overlap between identifiers. Tokens that appear in many class/method names
    (`fragment`, `view`, `on`, `get`) count little; rare ones (`draft`) count a lot."""

    def __init__(self) -> None:
        self.df: Counter[str] = Counter()
        self.names: set[str] = set()

    def observe(self, name: str) -> None:
        if name not in self.names:
            self.names.add(name)
            self.df.update(set(name_tokens(name)))

    def _idf(self, token: str) -> float:
        return math.log((1 + len(self.names)) / (1 + self.df[token])) + 1.0

    def similarity(self, a: str, b: str) -> float:
        ta, tb = set(name_tokens(a)), set(name_tokens(b))
        if not ta or not tb:
            return 0.0
        union = sum(self._idf(t) for t in ta | tb)
        return sum(self._idf(t) for t in ta & tb) / union


_PLAIN_WORD = re.compile(r"^[\w'\".,:;()\[\]-]+$")


def templates_close(a: str, b: str) -> bool:
    """Same message apart from a few plain words our normaliser did not recognise as variable
    (e.g. `Unknown mood: sad` vs `Unknown mood: happy`). URL/path placeholders and structure must
    be equal: `/v2/me` vs `/v2/entries` is a different endpoint, not a different value."""
    if a == b:
        return True
    ta, tb = a.split(), b.split()
    if len(ta) != len(tb) or not ta:
        return False
    diff = [(x, y) for x, y in zip(ta, tb) if x != y]
    if len(diff) > max(1, len(ta) // 4):
        return False
    return all(_PLAIN_WORD.match(x) and _PLAIN_WORD.match(y) for x, y in diff)


@dataclass
class Candidate:
    issue_id: str
    score: float
    rule: str


class Matcher:
    """Holds every known (signature -> issue) pair plus an inverted index for fuzzy candidates."""

    def __init__(self, config: GroupingConfig = DEFAULT_CONFIG,
                 releases_of: Callable[[str], Collection[str]] | None = None) -> None:
        self.config = config
        self.releases_of = releases_of        # issue id -> releases it has reports from (rename check)
        self.alias: dict[str, str] = {}                              # exact signature -> issue id
        self.exemplars: dict[str, list[Features]] = defaultdict(list)  # issue id -> features seen
        self.index: dict[tuple, set[str]] = defaultdict(set)         # rule key -> issue ids (blocking)
        self.names = NameSimilarity()

    # ---- bookkeeping
    def add(self, issue_id: str, signature: str, features: Features) -> None:
        self.alias[signature] = issue_id
        self.exemplars[issue_id].append(features)
        for key in self._block_keys(features):
            self.index[key].add(issue_id)
        for cls, method in features.frames:
            self.names.observe(cls)
            self.names.observe(method)

    def exact(self, signature: str) -> str | None:
        return self.alias.get(signature)

    # ---- fuzzy
    def _block_keys(self, f: Features) -> list[tuple]:
        """One key per rule, built from what that rule requires to be *equal*, so two signatures that
        share no key cannot match under any rule and are never compared:
          R1, R4: root type + template;  R2: the whole app call path;
          R3: root type + location + number of template words (templates_close needs equal length).
        All rules also need the same fatal flag and the same has-app-frames state."""
        base = (f.fatal, f.has_app_frames)
        keys: list[tuple] = [("R3", *base, f.root_type, f.location(self.config), len(f.template.split()))]
        if f.has_app_frames:
            keys.append(("R1/R4", *base, f.root_type, f.template))
            if f.app_thrown and len(f.frames) >= MIN_PATH_FRAMES:
                keys.append(("R2", *base, f.frames))
        return keys

    def candidates(self, f: Features) -> set[str]:
        """Blocking: only issues sharing a block key with f are compared (no linear scan)."""
        ids: set[str] = set()
        for key in self._block_keys(f):
            ids |= self.index.get(key, set())
        return ids

    def _r1_renamed(self, a: Features, b: Features) -> float | None:
        if a.root_type != b.root_type or a.template != b.template:
            return None
        ua, ub = units_with_methods(a), units_with_methods(b)
        if len(ua) < 2 or len(ub) < 2:          # no caller context: too little evidence for a rename
            return None
        if is_delegating(a.frames[0]) or is_delegating(b.frames[0]):
            return None                          # caller is identity there; exact signature decides
        (ca, ma), (cb, mb) = ua[0], ub[0]
        if ca == cb:
            return None                          # same throw-site class would have matched exactly
        site = max(self.names.similarity(ca, cb),
                   max(self.names.similarity(x, y) for x in ma for y in mb))
        if site < RENAME_MIN_SIMILARITY:
            return None
        ctx_a = [c for c, _ in ua[1:1 + CONTEXT_UNITS]]
        ctx_b = [c for c, _ in ub[1:1 + CONTEXT_UNITS]]
        if ctx_a[0] != ctx_b[0]:                  # the direct caller must be the same class
            return None
        same = sum(1 for x, y in zip(ctx_a, ctx_b) if x == y) / max(len(ctx_a), len(ctx_b))
        return 0.5 * site + 0.5 * same

    def _r3_variant_message(self, a: Features, b: Features) -> float | None:
        """Everything in the exact signature equal except a few plain words of the message."""
        if a.root_type != b.root_type or not templates_close(a.template, b.template):
            return None
        return 0.9 if a.location(self.config) == b.location(self.config) else None

    @staticmethod
    def _r4_delegation_changed(a: Features, b: Features) -> float | None:
        """Same throw-site class and same direct caller, but a renamed method crossed the accessor rule
        (`validateRoute` -> `checkRoute`), which changes the signature depth. Both cannot delegate:
        then the callers would be the identity (two Fragments reading one `binding`)."""
        if a.root_type != b.root_type or a.template != b.template:
            return None
        if is_delegating(a.frames[0]) == is_delegating(b.frames[0]):
            return None
        if len(a.units) < 2 or a.units[:2] != b.units[:2]:
            return None
        return 0.8

    @staticmethod
    def _r2_same_path(a: Features, b: Features) -> float | None:
        if not (a.app_thrown and b.app_thrown):
            return None
        if len(a.frames) < MIN_PATH_FRAMES or a.frames != b.frames:
            return None
        if a.root_type == b.root_type and a.template == b.template:
            return None                          # would be an exact match
        return 1.0

    def score(self, a: Features, b: Features) -> tuple[float, str] | None:
        if a.fatal != b.fatal or a.has_app_frames != b.has_app_frames:
            return None
        s = self._r3_variant_message(a, b)
        if s is not None:
            return s, "R3 variant message"
        if not a.has_app_frames:
            return None
        s = self._r2_same_path(a, b)
        if s is not None:
            return s, "R2 same call path"
        s = self._r1_renamed(a, b)
        if s is not None:
            return s, "R1 renamed throw site"
        s = self._r4_delegation_changed(a, b)
        if s is not None:
            return s, "R4 delegation changed"
        return None

    def fuzzy(self, f: Features, releases: Collection[str] = ()) -> Candidate | None:
        """Best existing issue for f, or None when nothing qualifies or the choice is ambiguous.
        `releases`: the releases the new group's reports come from (see the rename rule above)."""
        scored: list[Candidate] = []
        for issue_id in self.candidates(f):
            coexists = bool(self.releases_of and set(releases) & set(self.releases_of(issue_id)))
            best = max((s for e in self.exemplars[issue_id] if (s := self.score(f, e))
                        and not (coexists and s[1] in RENAME_RULES)), default=None)
            if best:
                scored.append(Candidate(issue_id, best[0], best[1]))
        if not scored:
            return None
        scored.sort(key=lambda c: (-c.score, c.issue_id))
        if len(scored) > 1 and scored[0].score - scored[1].score < MARGIN:
            return None
        return scored[0]
