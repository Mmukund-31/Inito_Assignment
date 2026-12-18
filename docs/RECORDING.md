# Screen recording script (about 4 minutes)

The assignment asks for: at least two weekly files processed one after the other, the issues and
statuses after each file, and the details of one issue. This script covers that and also shows a
`back` status, re-import refusal and persistence.

**Before you start**
- Use a terminal at least 160 columns wide, with a large font and a dark theme.
- Run `python tools/get_data.py <zip>` once if `data/` is empty.
- Clear the screen. Use `py` instead of `python` on Windows.

| # | Type | Point at / say |
|---|---|---|
| 1 | `python run.py --fresh --top 10` | "Interactive shell, standard library only, starting from an empty state. `--top 10` keeps lists short; `issues --all` shows everything." |
| 2 | `load data/reports-week1.txt` | **Summary:** 5,525 reports added, 54 duplicates, 19 invalid, with the reasons. "Truncated copies come before complete copies with the same ID, and the complete one is kept." **List:** 37 issues, all `new`. "Ranked by distinct people hit this week; crashes count double compared to caught errors." |
| 3 | `issues --all`, then scroll to ISS-0004 | "475 reports but only 2 users: a crash loop. Ranking by report count would put it near the top; here it sits near the bottom." |
| 4 | `load data/reports-week2.txt` | **Summary:** "changed code matched to existing issues: ISS-0006 (renamed throw site), ISS-0012 (same call path)". Release 4.3.0 renamed `DraftStore.autosave` to `DraftRepository.persistDraft` and turned an NPE into an IAE, and both kept their IDs. **List:** statuses are now `ongoing`. |
| 5 | `issues --status new` | Two genuinely new issues from 4.3.0: VoiceRecorder and SubscriptionPricing. |
| 6 | `issues --status quiet` | ISS-0020 (ThemeManager) had no reports this week. |
| 7 | `show ISS-0006` | **Details of one issue:** status and files seen, caught error, importance arithmetic, reports and users per file, first and last seen, releases, **both signatures** (DraftStore and DraftRepository), and the example stack trace. |
| 8 | `reports ISS-0006` | Every report in the issue, with time, file, release, user and device (paged). |
| 9 | `load data/reports-week3.txt`, then `issues --status back` | ISS-0020 is `back`: it went quiet in week 2 and reappeared in release 4.4.0. |
| 10 | `load data/reports-week3.txt` | "Identical content is refused, so it can't count as an extra week." |
| 11 | `quit`, then `python run.py load data/reports-week4.txt` | "State is saved in SQLite, so a new run continues: `Continuing from crashcat.db: 3 file(s)`. After week 4: 40 issues, 4 quiet." |
| 12 | (optional) `python -m pytest -q` | "147 tests, including the assignment's A/B status table, accuracy on the labelled sample, and a restart-equivalence check." |

To end, mention that DESIGN.md has the reasoning and numbers, and that `--fresh` (or `reset`) starts over
for another app's data, with nothing to configure.
