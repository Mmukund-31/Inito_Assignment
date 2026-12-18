"""Extract the features that identify an issue from one report, and build its exact signature.

The signature answers "is this the same bug?" for the common case where nothing in the code changed:

    fatal | root exception type | message template | first K app "units"

* fatal: crashed:yes vs crashed:no. A crash and a caught error take different code paths (one of them
  has a handler); crash tools such as Crashlytics also keep fatal and non-fatal issues apart.
* root exception type: the innermost `Caused by`, so wrapper exceptions do not matter.
* message template: message with variable values removed (normalize.message_template).
* units: the app frames of the root cause's full stack, with consecutive frames in the same top-level
  class collapsed into one unit, and only the simple class name kept. This tolerates a different throw
  site inside the same class (`ImageLoader.readAll` vs `.scale`), extracted helper methods, line shifts
  and package moves, while still separating different callers (`ProfileFragment` vs `SearchFragment`
  calling the same `BaseFragment.getBinding`).

If no app frame exists anywhere in the chain, the top platform frames of the root cause stand in.
Fuzzy matching (matcher.py) handles what the exact signature cannot: renamed classes or methods,
a changed exception type, a reworded message.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .appframes import app_prefix_of, is_app_frame
from .model import Report
from .normalize import frame_key, message_template, outer_class
from .trace import full_frames


@dataclass(frozen=True)
class GroupingConfig:
    """Knobs chosen by experiment (EXPERIMENTS.md, Phase 4). Defaults are the final choice."""
    k_units: int = 1            # how many collapsed app units go into the signature
    use_template: bool = True   # include the message template
    use_fatal: bool = True      # include crashed yes/no
    collapse_classes: bool = True
    fallback_frames: int = 3    # platform frames used when there are no app frames
    max_frames: int = 10        # app frames kept for fuzzy matching
    extend_on_accessor: bool = True   # add the caller unit when the top app frame only delegates


DEFAULT_CONFIG = GroupingConfig()


@dataclass(frozen=True)
class Features:
    fatal: bool
    root_type: str
    template: str
    units: tuple[str, ...]                     # collapsed app classes (simple names), top first
    frames: tuple[tuple[str, str], ...]        # app frames as (class, method), consecutive dups removed
    has_app_frames: bool
    fallback: tuple[tuple[str, str], ...] = field(default=())
    app_thrown: bool = False                   # the root cause was thrown by app code itself
    crosses_root: bool = False                 # top app unit and its caller come from different package roots

    def location(self, config: GroupingConfig = DEFAULT_CONFIG) -> str:
        """The "where" part of the signature: first K app units (one more after a delegating frame),
        or the top platform frames prefixed with `~` when there is no app frame."""
        if not self.has_app_frames:
            return "~" + ">".join(f"{c}.{m}" for c, m in self.fallback)
        k = config.k_units
        if config.extend_on_accessor and (is_delegating(self.frames[0]) or self.crosses_root):
            k += 1                             # the caller says which use of the helper/module failed
        if config.collapse_classes:
            return ">".join(self.units[:k])
        return ">".join(f"{c}.{m}" for c, m in self.frames[:k])

    def signature(self, config: GroupingConfig = DEFAULT_CONFIG) -> str:
        parts = [
            ("F" if self.fatal else "N") if config.use_fatal else "",
            self.root_type,
            self.template if config.use_template else "",
            self.location(config),
        ]
        return " | ".join(parts)


# Methods that only hand out or check state: when one of them is the top app frame the mistake is
# usually the caller's (e.g. a Fragment reading `binding` after onDestroyView), so the caller is
# part of the issue's identity. Same for code in shared base classes.
_DELEGATING_METHOD = re.compile(r"^(get|set|is|has|require|check|access)([A-Z_]|$)")
_BASE_CLASS = re.compile(r"^(Base|Abstract)[A-Z]")


def is_delegating(frame: tuple[str, str]) -> bool:
    cls, method = frame
    return bool(_DELEGATING_METHOD.match(method) or _BASE_CLASS.match(cls))


def _dedupe_consecutive(items):
    out = []
    for x in items:
        if not out or out[-1] != x:
            out.append(x)
    return out


def _crosses_root(app_frames: list, app_prefixes: tuple[str, ...]) -> bool:
    """True when the top app class and the next app class below it come from different learned package
    roots (`io.notekit.sync.Uploader` called by `com.acme.notes.SyncWorker`). That is a call across a
    module or library boundary: like an accessor, the code behind it is shared, so the caller is part of
    the identity. An unlisted library mistaken for app code is then still told apart by its app caller."""
    top_class = outer_class(app_frames[0].class_name)
    caller = next((f for f in app_frames if outer_class(f.class_name) != top_class), None)
    if caller is None:
        return False
    return app_prefix_of(app_frames[0], app_prefixes) != app_prefix_of(caller, app_prefixes)


def extract_features(report: Report, app_prefixes: tuple[str, ...],
                     config: GroupingConfig = DEFAULT_CONFIG) -> Features:
    chain = report.trace.chain
    stacks = full_frames(chain)
    root = chain[-1]

    # App frames: start at the root cause and walk outwards until some link has app frames.
    app_keys: list[tuple[str, str]] = []
    crosses_root = False
    for stack in reversed(stacks):
        app = [f for f in stack if is_app_frame(f, app_prefixes)]
        if app:
            app_keys = _dedupe_consecutive(frame_key(f) for f in app)[:config.max_frames]
            crosses_root = _crosses_root(app, app_prefixes)
            break

    units = tuple(_dedupe_consecutive(c for c, _ in app_keys))
    fallback = tuple(_dedupe_consecutive(frame_key(f) for f in stacks[-1]))[:config.fallback_frames]
    return Features(
        fatal=report.crashed,
        root_type=root.type,
        template=message_template(root.message),
        units=units,
        frames=tuple(app_keys),
        has_app_frames=bool(app_keys),
        fallback=fallback,
        app_thrown=bool(stacks[-1]) and is_app_frame(stacks[-1][0], app_prefixes),
        crosses_root=crosses_root,
    )
