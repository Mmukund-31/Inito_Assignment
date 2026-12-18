"""Turn raw frames and messages into stable, comparable forms.

Frames: line numbers are dropped (they shift every release); compiler-generated suffixes are removed
(`$1`, `$lambda$3`, `$$ExternalSyntheticLambda0`, `lambda$onCreate$0`) because their numbering changes
whenever unrelated code is added.

Messages: values that vary per occurrence (numbers, ids, hex, quoted values, file names, URL query
strings, enum-like constants, slugs) become placeholders, so `Unknown entry type: VIDEO` and
`Unknown entry type: VOICE` share the template `Unknown entry type: <c>`.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .model import Frame

# ---------------------------------------------------------------- frames

_SYNTHETIC_PART = re.compile(r"^(\d+|lambda.*|Lambda.*|.*ExternalSynthetic.*)$")


def normalize_class(class_name: str) -> str:
    """`com.app.EditorViewModel$onSave$1` -> `com.app.EditorViewModel$onSave`.
    Keeps named inner classes (`$Companion`, `$Adapter`), drops numbered/lambda ones."""
    outer, *inner = class_name.split("$")
    kept = [p for p in inner if p and not _SYNTHETIC_PART.match(p)]
    return "$".join([outer, *kept])


def outer_class(class_name: str) -> str:
    """Top-level class: `com.app.Foo$Bar$1` -> `com.app.Foo`."""
    return class_name.split("$", 1)[0]


def simple_name(class_name: str) -> str:
    """`com.app.feed.FeedAdapter` -> `FeedAdapter` (package dropped so moved code keeps its name)."""
    return class_name.rsplit(".", 1)[-1]


def normalize_method(method: str) -> str:
    """`onViewCreated$lambda$3` -> `onViewCreated`, `lambda$onCreate$0` -> `onCreate`,
    `access$000` -> `access`, `foo$default` -> `foo`."""
    if method.startswith("lambda$"):
        parts = [p for p in method.split("$")[1:] if p and not p.isdigit()]
        return parts[0] if parts else "lambda"
    return method.split("$", 1)[0] or method


@lru_cache(maxsize=1 << 16)
def frame_key(frame: Frame) -> tuple[str, str]:
    """(simple outer class, normalized method): the unit we compare frames by."""
    return simple_name(outer_class(frame.class_name)), normalize_method(frame.method)


# ---------------------------------------------------------------- messages

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s'\"<>]+", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PATH = re.compile(r"(?<![\w.])(?:/[\w.@%+-]+){2,}/?")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
_QUOTED = re.compile(r"'[^'\n]{0,200}'|\"[^\"\n]{0,200}\"|`[^`\n]{0,200}`")
# Hex ids (0x7f09, 4c2a91) and plain numbers share one placeholder: the same field can print as
# either (a hash that happens to contain no letters looks like a number).
_HEX = re.compile(r"\b0x[0-9a-f]+\b|\b(?=[0-9a-f]*\d)[0-9a-f]{6,}\b", re.IGNORECASE)
# Java identity hashes after `@` or `{` (`Adapter@9125472`, `ViewHolder{accdcfc`) may contain no digit.
_IDENTITY_HASH = re.compile(r"(?<=[@{])[0-9a-f]{1,16}\b")
# Short ids that mix letters and digits (`9d1c`, `x7k2`, `a1b2c3`): the number rule alone would leave
# `<n>d<n>c`, so two reports of one issue would differ. Any word with both a letter and a digit is a value.
# A decimal with a unit (`30.5s`, `1.5MB`) is one value too.
_MIXED = re.compile(r"\b(?=[A-Za-z]*\d)(?=[\d.,]*[A-Za-z])(?:\d+[.,])?[A-Za-z0-9]{2,}\b")
_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")
_SLUG = re.compile(r"\b(?=\w*[a-z])[A-Za-z]+(?:[-_][A-Za-z0-9]+)+\b")   # quiet-letters, pt_BR, tag-work
_CONSTANT = re.compile(r"\b[A-Z][A-Z0-9]{2,}\b")                        # VIDEO, CHECKLIST, HTTP
_SPACES = re.compile(r"\s+")

# While templating, each placeholder is parked as one private-use Unicode character. Such a
# character contains no digits or letters, so later rules cannot rewrite the placeholder itself
# (e.g. the CONSTANT rule must not touch `<url ...>`, the NUMBER rule must not touch an index).
_TOKEN_BASE = 0xE000
_TOKEN = re.compile("[" + chr(0xE000) + "-" + chr(0xF8FF) + "]")

MAX_MESSAGE_CHARS = 2000   # raw text considered (bounds the regex work)
MAX_TEMPLATE_CHARS = 150   # template is cut *after* normalising, so equal structure gives equal prefixes


def _url_template(url: str) -> str:
    """Keep host and path (they identify the endpoint); drop query values and fragment."""
    base, _, query = url.partition("?")
    base = base.split("#", 1)[0].split("://", 1)[-1]
    base = re.sub(r"/[^/]*\d[^/]*", "/<n>", base)                        # path segments with ids
    keys = sorted({kv.split("=", 1)[0] for kv in query.split("&") if kv}) if query else []
    return f"<url {base}{'?' + '&'.join(keys) if keys else ''}>"


def _path_template(path: str) -> str:
    """Keep the directories (they say *where*), drop the file name and id-like segments."""
    segments = path.rstrip("/").split("/")[1:]
    kept = ["<n>" if re.search(r"\d", s) else s for s in segments[:-1]]
    return "/" + "/".join(kept + ["<file>"])


def message_template(message: str) -> str:
    """First line of the message with variable parts replaced by placeholders."""
    first_line = message.splitlines()[0] if message else ""
    text = _TOKEN.sub("", first_line[:MAX_MESSAGE_CHARS])
    saved: list[str] = []

    def protect(replacement):
        def sub(m: re.Match) -> str:
            saved.append(replacement(m.group(0)) if callable(replacement) else replacement)
            return chr(_TOKEN_BASE + len(saved) - 1)
        return sub

    for pattern, replacement in ((_URL, _url_template), (_EMAIL, "<email>"), (_PATH, _path_template),
                                 (_UUID, "<uuid>"), (_QUOTED, "<q>"), (_IDENTITY_HASH, "<n>"),
                                 (_HEX, "<n>"), (_MIXED, "<n>"), (_NUMBER, "<n>"),
                                 (_SLUG, "<id>"), (_CONSTANT, "<c>")):
        text = pattern.sub(protect(replacement), text)
    text = _TOKEN.sub(lambda m: saved[ord(m.group(0)) - _TOKEN_BASE], text)
    return _SPACES.sub(" ", text).strip()[:MAX_TEMPLATE_CHARS]


# ---------------------------------------------------------------- tokens (for fuzzy matching)

_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


def name_tokens(name: str) -> list[str]:
    """`DraftRepository.persistDraft` -> ['draft', 'repository', 'persist', 'draft']."""
    return [t.lower() for t in _CAMEL.findall(name)]
