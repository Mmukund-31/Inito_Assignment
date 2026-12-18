# crashcat: Crash Report Categoriser

Reads weekly files of mobile-app crash reports, groups them into issues, keeps stable issue IDs and
statuses (`new`, `ongoing`, `back`, `quiet`) across files, and ranks issues by how many people they hurt
right now. It uses only the Python standard library.

- **[DESIGN.md](DESIGN.md)**: the four design questions, with what was chosen, what was rejected, and the evidence (two pages).
- **[EXPERIMENTS.md](EXPERIMENTS.md)**: the full log behind it: every experiment, its numbers and conclusions.

## 1. Setup (Windows, macOS, Linux)

You need **Python 3.10 or newer**. Nothing else is needed to run the program; `pytest` is needed only to
run the tests.

| OS | Install Python | Command used below as `python` |
|---|---|---|
| Windows 10/11 | python.org installer, or `winget install Python.Python.3.12` | `py` (the launcher), or `python` if it is on PATH |
| macOS | python.org installer, or `brew install python` | `python3` |
| Linux | usually preinstalled; otherwise `sudo apt install python3` | `python3` |

```sh
git clone https://github.com/Mmukund-31/Inito_Assignment.git
cd Inito_Assignment
python --version            # must print 3.10 or newer
```

**Get the sample data.** It is not committed. Download `sample-data.zip` from the assignment page
(https://github.com/Inito-Team/hiring-assignments/tree/main/crash-report-categoriser), then:

```sh
python tools/get_data.py path/to/sample-data.zip      # extracts the .txt files into ./data
```

This creates `data/reports-week1.txt` … `data/reports-week4.txt` and `data/labelled-sample.txt`.
Unzipping by hand and copying the five `.txt` files into `data/` works just as well.

## 2. Run

`run.py` runs the program straight from the checkout, with no install step.

**Process the weekly files in order** (one-shot). After each file it prints the processing summary and
the ranked issue list:

```sh
python run.py --fresh load data/reports-week1.txt data/reports-week2.txt data/reports-week3.txt data/reports-week4.txt
```

**Or one file at a time.** State is saved in `crashcat.db`, so each run continues from the last:

```sh
python run.py --fresh load data/reports-week1.txt     # --fresh: start from an empty state
python run.py load data/reports-week2.txt             # week 2 statuses are relative to week 1
python run.py -c "show ISS-0006; reports ISS-0006"
```

**Or interactively:**

```sh
python run.py --fresh
crashcat> load data/reports-week1.txt
crashcat> load data/reports-week2.txt
crashcat> issues --status back
crashcat> show ISS-0020
crashcat> reset
crashcat> quit
```

**For a new dataset** (for example another app), start from an empty state with `--fresh` (or `reset`
in the shell), then load its files in order. The app's package names are learned from the data, so
nothing needs configuring.

### Commands

| Command | What it does |
|---|---|
| `load <file> [file ...] [--force]` | Process weekly files in order. Each file prints the summary (reports added to issues, duplicates, invalid with reasons, issue counts by status, changed code matched to existing issues), then the ranked issue list. A file whose exact content was already loaded is skipped unless `--force`. |
| `issues [--all \| --top N] [--status S]` | Ranked issue list after the latest file. `--status` shows only `new`, `ongoing`, `back` or `quiet` issues and keeps their overall rank. |
| `show <ID>` | One issue in full: title, status and files seen, crash or caught, importance and how it was computed, reports and distinct users (total and per file), first and last seen, releases with counts, all signatures that matched it, an example report and its stack trace. `show 6` works too. |
| `reports <ID> [--all]` | Every report grouped into the issue: ID, time, file, release, user, device (first 50 unless `--all`). |
| `files` | Files processed so far, in order. |
| `reset` | Forget all files, reports and issues (including `crashcat.db`); IDs restart at ISS-0001. |
| `help`, `quit` | |

Options: `--fresh` (start empty), `--db PATH` (state file, default `crashcat.db` in the current
directory), `--no-db` (memory only), `--top N` (shorter lists), `--no-color`. Colour is used only on a
terminal, and `NO_COLOR` is honoured.

### Reading the issue list

`USERS NOW` and `REPORTS NOW` count the latest file; `USERS` and `REPORTS` are all-time. Issues are
ordered by distinct users affected in the latest file, with crashes weighted 1.0 and caught errors 0.5;
`quiet` issues come last. Message placeholders in titles (`<n>`, `<q>`, `<uuid>` …) mark values that
vary between reports of the same issue.

## 3. Tests and tools

```sh
python -m pip install pytest      # inside a virtual environment if your OS requires it
python -m pytest -q               # 233 tests, ~15 s
```

Tests that need the sample data are skipped if `data/` is empty. They cover:
- the parser: every malformed input found in the data, unqualified exception names, time-zone offsets, `Caused by` / `Suppressed` / `... N more` combinations, and a fuzz test;
- grouping accuracy on the labelled sample and on synthetic apps;
- 20 adversarial grouping scenarios, scored as false merges and false splits;
- app package detection for multi-module apps, separate package roots, unusual naming and dominating libraries;
- the assignment's A/B status table, and statuses on the real weeks;
- ranking, including ties, users without IDs, and crash vs caught ordering;
- the CLI, including paths with spaces, invalid commands and missing files;
- persistence: restart equivalence, interrupted imports, failed saves and corrupted state files.

Some figures are measured rather than tested. For those, the tools below reproduce them (on macOS and
Linux, or with GNU make, `make test` / `make eval` / `make synth` / `make adversarial` / `make bench` do the same):

```sh
python tools/evaluate.py data/labelled-sample.txt        # baselines vs crashcat, tune/validate halves
python tools/synth_eval.py --apps 12 --first-seed 101    # held-out synthetic apps
python tools/adversarial.py                              # adversarial scenarios: false merges / false splits
python tools/bench.py --scales 1 10 50 --memory          # scale benchmark (add --profile for hotspots)
python tools/bench.py --issues 300 3000 10000            # many distinct issues
python tools/bench.py --hot-class 1000 4000              # worst case: thousands of issues in one class
```

## 4. Operating system used

Developed and tested on **Windows 11 Home** (build 26300) with **Python 3.14.4**. The full test suite
also passes on **Python 3.10.22**, the minimum supported version. GitHub Actions
(`.github/workflows/tests.yml`) runs the suite on Ubuntu, Windows and macOS with Python 3.10, 3.12
and 3.14. Line endings are normalised by
`.gitattributes`, and input files may use LF or CRLF, with or without a BOM.

## 5. How AI tools were used

This project was built with **Claude Code (Claude Opus 5.5)** as a pair programmer.
- **My part.** I set the plan and the working rules:
  - phases, with tests and a commit after each;
  - evidence-driven decisions logged in EXPERIMENTS.md;
  - no app-specific names hardcoded;
  - tuning on one half of the labelled data and validating on the other, plus synthetic apps from other domains.

  I decided the open questions: an exception-type change on an identical app call path is the same issue; identical re-imports are refused; state lives in SQLite; the data is not committed.

  I reviewed the results at each phase.
- **The assistant's part.** It explored the data, wrote most of the code, tests, tools and documents, and ran every experiment.

  Every number quoted in DESIGN.md and EXPERIMENTS.md comes from a script in this repository and can be re-run.

## 6. Assumptions

**Reports and validity**
1. **A valid report** has all of the following:
   - a header with a non-empty ID;
   - a `time` that is a real ISO-8601 date-time;
   - a non-empty `release` and `device`;
   - `crashed` equal to `yes` or `no`, in any case (`true/false/1/0/y/n` are also accepted);
   - a stack trace with an exception line and at least one `at` frame.

   Anything else is invalid, and the summary gives the reason.
2. **Times.** Times without a zone are taken as UTC, and offsets are converted to UTC. Times are shown in UTC (`Z`). Phrases like `yesterday`, impossible dates, and malformed or out-of-range offsets (`+12:99`, `+13:60`, beyond ±14:00) are invalid.
3. **Only valid reports claim an ID.** A later valid report whose ID is already claimed, in this file or an earlier one, is a duplicate. The real files contain truncated copies that come *before* the complete copy with the same ID; the complete copy is kept.
4. **Truncated traces.** A report whose trace is cut off inside a frame line is invalid (it ends without a location).
5. **Missing users.** A missing, empty, `null`, `none`, `-` or `n/a` user still gives a valid report. It counts toward reports but not toward distinct users.
6. **Fields.** Field order does not matter, unknown fields are ignored, and if a field repeats, the first value wins. The blank line between fields and trace may be missing; the trace then starts at the first `at` frame or exception line, whether or not the exception has a package (`IOException: disk full`).

**Files**

7. **Every loaded file is one week**, in load order. That includes a file that is empty or entirely invalid, after which every issue is `quiet`.
8. **Re-loading identical content** (same SHA-256) is refused with a message, because it would otherwise count as an extra week. `load --force` processes it anyway, and all its reports are then duplicates.

**Issues**

9. **Crash vs caught is part of an issue's identity.** The same failure as a crash and as a handled error are two issues, because the fix differs.
10. **Exception type changes.** A type change with an identical app call path (for example `NullPointerException` → `IllegalArgumentException` from a `requireNotNull`) is the same issue. A type change inside library code is not.
11. **Titles and signatures.** An issue's title is fixed when it is created. Later signatures (such as renamed code) are listed by `show`.
12. **Package prefixes.** The app's package prefixes are learned from the first file with valid reports and kept until `reset`, so signatures stay stable across files.

## 7. Layout

```
src/crashcat/   parser.py trace.py (input) · normalize.py appframes.py fingerprint.py (signature)
                matcher.py tracker.py (identity, status) · ranking.py · session.py store.py (state)
                display.py cli.py (output)
tests/          pytest suite         tools/  evaluation, synthetic apps, benchmark, data extractor
run.py          no-install launcher  docs/RECORDING.md  script for the screen recording
```
