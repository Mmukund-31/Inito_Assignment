"""Decide which stack frames belong to the app itself, without knowing the app.

Idea: frames from the platform (java, android, kotlin...) and well-known libraries appear in crashes of
every app, so they say little about *which bug* it is. The app's own package is whatever non-platform
package prefix shows up in the largest number of reports. We learn it from the data:

1. Take every frame's package prefix (first two package segments, e.g. `com.driftwood`).
2. Ignore platform prefixes (never app code) and, in a first pass, well-known library prefixes.
3. The prefix found in the most reports is the app; other prefixes that reach at least
   `RELATIVE_COVERAGE` of its report count are kept too (multi-module apps).
4. If nothing remains, retry allowing library prefixes (an app published under e.g. `com.google.*`).
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
from typing import Iterable

from .model import Frame, Report

# Platform/runtime code: never the app.
PLATFORM_PREFIXES = (
    "java.", "javax.", "jdk.", "sun.", "com.sun.", "kotlin.", "kotlinx.", "android.", "androidx.",
    "com.android.", "dalvik.", "libcore.", "org.apache.harmony.", "org.json.", "org.xml.", "org.w3c.",
    "junit.", "org.junit.",
)
# Popular third-party libraries: not the app, unless nothing else is found.
LIBRARY_PREFIXES = (
    "okhttp3.", "okio.", "retrofit2.", "com.squareup.", "com.google.", "io.reactivex.", "rx.",
    "io.grpc.", "com.facebook.", "com.bumptech.", "coil.", "io.coil_kt.", "dagger.", "io.ktor.",
    "org.jetbrains.", "org.chromium.", "com.fasterxml.", "io.sentry.", "com.crashlytics.", "timber.",
    "org.koin.", "io.realm.", "net.sqlcipher.", "org.greenrobot.", "com.airbnb.", "io.flutter.",
    "com.jakewharton.", "org.apache.", "org.slf4j.", "ch.qos.",
)
RELATIVE_COVERAGE = 0.05
PREFIX_SEGMENTS = 2


@lru_cache(maxsize=1 << 16)
def package_prefix(symbol: str) -> str | None:
    """First PREFIX_SEGMENTS package segments of a frame symbol (`com.app.ui.Foo.bar` -> `com.app`).
    Package segments are the lowercase-initial ones before the class name. Unconventional capitalised
    packages (`com.Acme.App.Foo.bar`) still give two segments when a class and method follow them."""
    parts = symbol.split(".")
    package = []
    for p in parts[:-1]:          # the last part is the method
        if not p or not p[0].islower():
            break
        package.append(p)
    if len(package) < PREFIX_SEGMENTS and len(parts) >= PREFIX_SEGMENTS + 2 and all(parts[:PREFIX_SEGMENTS]):
        package = parts[:PREFIX_SEGMENTS]
    if not package:
        return None
    return ".".join(package[:PREFIX_SEGMENTS]) + "."


def _report_frames(report: Report) -> Iterable[Frame]:
    for link in report.trace.chain:
        yield from link.frames


def infer_app_prefixes(reports: Iterable[Report]) -> tuple[str, ...]:
    """Learn the app's package prefixes from a batch of reports (see module docstring)."""
    coverage: Counter[str] = Counter()
    for r in reports:
        prefixes = {package_prefix(f.symbol) for f in _report_frames(r)}
        coverage.update(p for p in prefixes if p and not p.startswith(PLATFORM_PREFIXES))
    for allow_libraries in (False, True):
        candidates = {p: n for p, n in coverage.items() if allow_libraries or not p.startswith(LIBRARY_PREFIXES)}
        if candidates:
            top = max(candidates.values())
            return tuple(sorted(p for p, n in candidates.items() if n >= RELATIVE_COVERAGE * top))
    return ()


def app_prefix_of(frame: Frame, app_prefixes: tuple[str, ...]) -> str | None:
    """Which learned app prefix the frame belongs to (None if it is not app code)."""
    return next((p for p in app_prefixes if frame.symbol.startswith(p)), None)


def is_app_frame(frame: Frame, app_prefixes: tuple[str, ...]) -> bool:
    return _is_app_symbol(frame.symbol, app_prefixes)


@lru_cache(maxsize=1 << 16)
def _is_app_symbol(symbol: str, app_prefixes: tuple[str, ...]) -> bool:
    """A learned prefix can be broad (`com.` when packages are capitalised), so platform frames are never
    app code, and library frames are app code only if the app itself was learned under that library's
    namespace (e.g. an app published as `com.google.*`)."""
    if not app_prefixes or not symbol.startswith(app_prefixes) or symbol.startswith(PLATFORM_PREFIXES):
        return False
    if symbol.startswith(LIBRARY_PREFIXES):
        return any(symbol.startswith(p) and p.startswith(LIBRARY_PREFIXES) for p in app_prefixes)
    return True
