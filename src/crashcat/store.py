"""SQLite persistence, so issue IDs and history survive between runs.

Only facts are stored: processed files, each issue's fixed fields, every signature in the order it
was attached (with the features the fuzzy matcher needs), and one row per grouped report. Everything
else (counts, users, releases, first/last seen, status) is derived. A restart rebuilds the session by
replaying these rows through the same code that built it, so the restored state equals the original
by construction (tests/test_store.py checks it).

Each processed file is written in one transaction after it has been fully processed: a crash
mid-file leaves the database as it was before that file.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime

from .fingerprint import Features
from .tracker import Issue, IssueTracker, ReportRef

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    idx INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS issues (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, fatal INTEGER NOT NULL,
    example_trace TEXT NOT NULL, example_report_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS signatures (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, signature TEXT NOT NULL UNIQUE,
    issue_id TEXT NOT NULL REFERENCES issues(id), features TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
    issue_id TEXT NOT NULL REFERENCES issues(id), file_index INTEGER NOT NULL,
    time TEXT NOT NULL, release TEXT NOT NULL, user TEXT, device TEXT NOT NULL);
"""


def features_to_json(f: Features) -> str:
    return json.dumps(asdict(f), separators=(",", ":"))


def features_from_json(text: str) -> Features:
    d = json.loads(text)
    return Features(fatal=d["fatal"], root_type=d["root_type"], template=d["template"],
                    units=tuple(d["units"]), frames=tuple(tuple(x) for x in d["frames"]),
                    has_app_frames=d["has_app_frames"], fallback=tuple(tuple(x) for x in d["fallback"]),
                    app_thrown=d["app_thrown"], crosses_root=d.get("crosses_root", False))


class StoreError(Exception):
    pass


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        self.db = sqlite3.connect(path)
        try:
            self.db.executescript(SCHEMA)          # fails with DatabaseError on a corrupted file
            version = self._meta("schema_version")
            if version is None:
                self._set_meta("schema_version", SCHEMA_VERSION)
                self.db.commit()
            elif version != SCHEMA_VERSION:
                raise StoreError(f"{path} was written by an incompatible version (schema {version}); "
                                 f"start fresh with --fresh or use another --db file")
        except BaseException:
            self.db.close()                        # release the file (Windows locks open files)
            raise

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------ meta
    def _meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ------------------------------------------------------------ write
    def save_file(self, file_index: int, name: str, sha256: str, prefixes: tuple[str, ...] | None,
                  new_issues: list[Issue], new_signatures: list[tuple[str, str, Features]],
                  refs: list[tuple[str, ReportRef]]) -> None:
        """Append everything one processed file added, atomically."""
        with self.db:                                     # one transaction
            self.db.execute("INSERT INTO files(idx, name, sha256) VALUES(?, ?, ?)", (file_index, name, sha256))
            if prefixes is not None:
                self._set_meta("app_prefixes", json.dumps(list(prefixes)))
            self.db.executemany(
                "INSERT INTO issues(id, title, fatal, example_trace, example_report_id) VALUES(?, ?, ?, ?, ?)",
                [(i.id, i.title, int(i.fatal), i.example_trace, i.example_report_id) for i in new_issues])
            self.db.executemany(
                "INSERT INTO signatures(signature, issue_id, features) VALUES(?, ?, ?)",
                [(sig, issue_id, features_to_json(f)) for sig, issue_id, f in new_signatures])
            self.db.executemany(
                "INSERT INTO reports(id, issue_id, file_index, time, release, user, device) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                [(r.id, issue_id, r.file_index, r.time.isoformat(), r.release, r.user, r.device)
                 for issue_id, r in refs])

    def clear(self) -> None:
        with self.db:
            for table in ("reports", "signatures", "issues", "files"):
                self.db.execute(f"DELETE FROM {table}")
            self.db.execute("DELETE FROM meta WHERE key != 'schema_version'")
            self.db.execute("DELETE FROM sqlite_sequence")

    # ------------------------------------------------------------ read
    def is_empty(self) -> bool:
        return self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0

    def restore(self, tracker: IssueTracker) -> tuple[list[tuple[str, str]], set[str], tuple[str, ...] | None]:
        """Replay stored facts into an empty tracker. Returns (files, seen report ids, app prefixes)."""
        files = [(n, s) for n, s in self.db.execute("SELECT name, sha256 FROM files ORDER BY idx")]
        for row in self.db.execute("SELECT id, title, fatal, example_trace, example_report_id FROM issues ORDER BY rowid"):
            tracker.issues[row[0]] = Issue(id=row[0], title=row[1], fatal=bool(row[2]),
                                           example_trace=row[3], example_report_id=row[4])
        for sig, issue_id, feats in self.db.execute("SELECT signature, issue_id, features FROM signatures ORDER BY seq"):
            tracker.matcher.add(issue_id, sig, features_from_json(feats))
            tracker.issues[issue_id].signatures.append(sig)
        tracker.file_count = len(files)
        seen: set[str] = set()
        strings: dict[str, str] = {}
        share = lambda s: None if s is None else strings.setdefault(s, s)     # noqa: E731
        for rid, issue_id, idx, time, release, user, device in self.db.execute(
                "SELECT id, issue_id, file_index, time, release, user, device FROM reports ORDER BY seq"):
            tracker.issues[issue_id].add_report(
                ReportRef(rid, datetime.fromisoformat(time), share(release), share(user), share(device), idx))
            seen.add(rid)
        raw = self._meta("app_prefixes")
        prefixes = tuple(json.loads(raw)) if raw else None
        return files, seen, prefixes
