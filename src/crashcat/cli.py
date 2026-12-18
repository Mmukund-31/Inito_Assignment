"""Command-line interface.

Interactive shell:
    python -m crashcat
One-shot (runs the command(s) and exits):
    python -m crashcat load data/reports-week1.txt data/reports-week2.txt
    python -m crashcat -c "load data/reports-week1.txt; show ISS-0001"

State (issues, IDs, history) is kept in a SQLite file, crashcat.db in the current directory by
default, so the next run continues where the last stopped. --fresh starts over; --no-db keeps
state in memory only; `reset` clears it from inside the shell.
"""
from __future__ import annotations

import argparse
import cmd
import os
import shlex
import sqlite3
import sys

from . import display
from .session import Session
from .store import Store, StoreError
from .tracker import BACK, NEW, ONGOING, QUIET


def split_args(arg: str) -> list[str]:
    """Split a command line, allowing quoted paths with spaces and Windows backslashes."""
    try:
        parts = shlex.split(arg, posix=False)
    except ValueError:                       # unbalanced quote: fall back to whitespace split
        parts = arg.split()
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


class Shell(cmd.Cmd):
    intro = ("Crash Report Categoriser. Type `help` for commands.\n"
             "Start with: load <weekly file> [more files ...]")
    prompt = "crashcat> "

    def __init__(self, session: Session, top: int | None = None, color: bool | None = None, stdout=None):
        super().__init__(stdout=stdout)
        self.session = session
        self.top = top
        self.color = display.use_color() if color is None else color

    def say(self, text: str = "") -> None:
        print(text, file=self.stdout)

    def _issue(self, arg: str):
        parts = split_args(arg)
        if not parts:
            self.say("Which issue? e.g. `show ISS-0001`")
            return None, []
        key = parts[0].upper()
        if key.isdigit():
            key = f"ISS-{int(key):04d}"
        issue = self.session.tracker.issues.get(key)
        if issue is None:
            self.say(f"No issue {parts[0]}. `issues` lists them.")
        return issue, parts[1:]

    # ------------------------------------------------------------ commands
    def do_load(self, arg: str) -> None:
        """load <file> [file ...] [--force]
        Process weekly files in the given order. After each file: the processing summary and the
        ranked issue list. Files whose exact content was already loaded are skipped unless --force."""
        parts = split_args(arg)
        force = "--force" in parts
        paths = [p for p in parts if p != "--force"]
        if not paths:
            self.say("Usage: load <file> [file ...] [--force]")
            return
        for path in paths:
            try:
                summary = self.session.load(path, force=force)
            except OSError as e:
                self.say(f"Cannot read {path}: {e.strerror or e}")
                continue
            except sqlite3.Error as e:
                self.say(f"Could not save the state after {path}: {e}. Nothing from this file was kept.")
                break
            self.say(display.summary_text(summary, self.session, self.color))
            if not summary.skipped:
                self.say()
                self.say(display.issues_text(self.session, self.top, self.color))
            self.say()

    def do_issues(self, arg: str) -> None:
        """issues [--all | --top N] [--status new|ongoing|back|quiet]
        Ranked issue list for the latest processed file, optionally only one status."""
        usage = "Usage: issues [--all | --top N] [--status new|ongoing|back|quiet]"
        parts = split_args(arg)
        top, status = self.top, None
        try:
            if "--all" in parts:
                top = None
            elif "--top" in parts:
                top = int(parts[parts.index("--top") + 1])
            if "--status" in parts:
                status = parts[parts.index("--status") + 1].lower()
                if status not in (NEW, ONGOING, BACK, QUIET):
                    raise ValueError(status)
        except (IndexError, ValueError):
            self.say(usage)
            return
        self.say(display.issues_text(self.session, top, self.color, status))

    def do_show(self, arg: str) -> None:
        """show <ID>
        Everything about one issue: status, counts, timestamps, releases, signatures, example trace."""
        issue, rest = self._issue(arg)
        if issue:
            self.say(display.issue_text(self.session, issue, self.color, trace_lines=10_000 if "--full" in rest else 25))

    def do_reports(self, arg: str) -> None:
        """reports <ID> [--all]
        List the reports grouped into an issue (first 50 unless --all)."""
        issue, rest = self._issue(arg)
        if issue:
            self.say(display.reports_text(issue, None if "--all" in rest else 50))

    def do_files(self, arg: str) -> None:
        """files
        List the files processed so far, in order."""
        self.say(display.files_text(self.session))

    def do_reset(self, arg: str) -> None:
        """reset
        Forget all files, reports and issues and start from scratch."""
        self.session.reset()
        self.say("State cleared. Issue IDs start again at ISS-0001.")

    def do_quit(self, arg: str) -> bool:
        """quit
        Leave the program."""
        return True

    do_exit = do_quit
    do_EOF = do_quit

    def emptyline(self) -> bool:            # do not repeat the last command on Enter
        return False

    def default(self, line: str) -> None:
        self.say(f"Unknown command: {line.split()[0]}. Type `help`.")

    def onecmd(self, line: str) -> bool:
        try:
            return super().onecmd(line)
        except KeyboardInterrupt:
            self.say("Interrupted.")
            return False


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="crashcat", description="Group crash reports into issues and track them across weekly files.")
    ap.add_argument("-c", "--commands", help='commands separated by ";", e.g. "load w1.txt; show ISS-0001"')
    ap.add_argument("--top", type=int, default=None, help="show only the top N issues in lists (default: all)")
    ap.add_argument("--no-color", action="store_true", help="plain output")
    ap.add_argument("--db", default="crashcat.db", help="state file (default: crashcat.db in the current directory)")
    ap.add_argument("--fresh", action="store_true", help="forget the stored state before starting")
    ap.add_argument("--no-db", action="store_true", help="keep state in memory only")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="one command to run, e.g. `load w1.txt w2.txt`")
    return ap


def _open_store(path: str, fresh: bool) -> Store | None:
    """Open (or create) the state file. With --fresh an unreadable or incompatible file is replaced."""
    try:
        store = Store(path)
    except (StoreError, sqlite3.Error) as e:
        if not fresh:
            print(f"Cannot use state file {path}: {e}\n"
                  f"Start over with --fresh (replaces it) or choose another file with --db.", file=sys.stderr)
            return None
        try:
            os.remove(path)
            store = Store(path)
        except (OSError, StoreError, sqlite3.Error) as e2:
            print(f"Cannot replace state file {path}: {e2}", file=sys.stderr)
            return None
        print(f"Replaced unreadable state file {path}.", file=sys.stderr)
        return store
    except OSError as e:
        print(f"Cannot use state file {path}: {e}", file=sys.stderr)
        return None
    if fresh:
        store.clear()
    return store


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")      # never die on a character the console can't show
    store = None
    if not args.no_db:
        store = _open_store(args.db, args.fresh)
        if store is None:
            return 2
    session = Session(store=store)
    shell = Shell(session, top=args.top, color=False if args.no_color else None)
    if session.files:
        print(f"Continuing from {args.db}: {len(session.files)} file(s) processed, {len(session.tracker.issues)} "
              f"issues. (`reset` or --fresh to start over)\n")
    try:
        return _run(shell, args)
    finally:
        if store is not None:
            store.close()


def _run(shell: Shell, args: argparse.Namespace) -> int:
    lines = []
    if args.commands:
        lines += [c.strip() for c in args.commands.split(";") if c.strip()]
    if args.command:
        lines.append(" ".join(f'"{a}"' if " " in a else a for a in args.command))
    if not lines:
        try:
            shell.cmdloop()
        except KeyboardInterrupt:
            print()
        return 0
    for line in lines:
        if shell.onecmd(line):
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
