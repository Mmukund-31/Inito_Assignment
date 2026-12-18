# Design

Evidence comes from three places:
- `data/labelled-sample.txt` (500 reports, 37 issues), split into issue-stratified *tune* and *validate* halves. Rules were chosen on *tune* only.
- Hand inspection of every new issue and every fuzzy decision on weeks 1–4.
- Synthetic apps from `tools/synth.py`, which share nothing with the sample app and have known ground truth. Seeds 1–8 were used while developing and **seeds 101–112 were held out**.

The full log, including rejected ideas, is in `EXPERIMENTS.md`.

## 1. Same issue

**Chosen.** Two reports are the same issue when their signatures are equal:

`crashed | root exception type | message template | location`

- **Root**: the innermost `Caused by:`. `Suppressed:` blocks are never the cause, and `... N more` frames are restored from the enclosing exception.
- **Location**: the first *app* class on the stack, walking outward from the throw. Consecutive frames in the same class count as one unit, and line numbers, lambda/`$1` suffixes and packages are dropped. If that class only delegates (`get*/set*/is*/require*/check*`, `Base*`/`Abstract*`), the caller's class is added, because the bug is the caller's.
- **App frames** are recognised by package prefixes learned from the data, with **no app names hardcoded**. A prefix is kept if it is not a platform or known library package and appears in at least 25% as many reports as the most common one. This yields `com.driftwood.` here, and whatever each hidden app uses.
- **Template**: variable values in the message are replaced with placeholders: numbers, hex, identity hashes, UUIDs, quoted values, emails, file names, and URL query values. URL hosts and paths are kept, because `/me` and `/entries` are different failures.
- **No app frame**: the location becomes the top 3 platform frames.

A file's reports are grouped by signature first, so the order of reports inside a file cannot change the result.

| Measured on the labelled sample (all 500) | groups | pair P | pair R | pair F1 | B³ F1 |
|---|---|---|---|---|---|
| hash of whole trace | 345 | 1.000 | 0.164 | 0.282 | 0.317 |
| top frame (no line no.) | 36 | 0.934 | 0.872 | 0.902 | 0.921 |
| type + message with digits removed | 111 | 0.953 | 0.907 | 0.930 | 0.888 |
| **crashcat** (validate half / all) | 36 / 37 | 1.000 | 1.000 | **1.000** | 1.000 |
| **crashcat, 12 held-out synthetic apps** (4 weeks each) | – | – | – | **0.998** | 0.996 |

**Rejected:**
- **Exact frames.** These split issues whose throwing method varies inside one class (`EntryDao_Impl.update/insert`, `ImageLoader.readAll/decode`).
- **Two caller levels (K=2).** It scores equally on the sample, but it splits one bug reached from two callers; synthetic F1 falls to 0.944.
- **Ignoring `crashed`.** That merges labelled 17/35: one is a crash and the other a handled error with a different fix.

**Known limitation.** Two bugs thrown from the same non-delegating helper, with the same exception, message and fatality, differing only in the caller, are merged (the synthetic `hard_pair`). This is the price of not splitting multi-caller bugs, which are more common.

## 2. Importance

**Chosen.** Issues are ranked by **distinct users affected in the latest file × severity**, where a crash counts 1.0 and a caught error 0.5. Ties are broken by reports in the latest file, then all-time users. `quiet` issues go last, since they hurt nobody this week. Reports without a user ID count toward reports but not users. The `show` command prints the score and how it was computed.

**Evidence (week 4):**

| Measure | What it does | Verdict |
|---|---|---|
| reports this week | `MoodWidgetRenderer` ranks **#2** with 886 reports from **2 users** (a crash loop; the median issue has ≈1.03 reports per user) | rejected |
| users, all time | `Socket closed` ranks #4 on 877 historical users, with 134 this week | rejected: measures the past |
| **users this week × severity** | the crash loop drops to #35; the biggest current crashes lead | **chosen** |

The 0.5 weight for caught errors is a judgement, not fitted to data. A crash ends the session, while a handled error usually degrades a feature.

## 3. Identity across releases

**Chosen.**
- An issue gets a sequential ID (`ISS-0001`) when it is created and keeps every signature it has ever matched. Old releases therefore keep matching exactly.
- Nothing is renamed, reused or merged retroactively.
- Status is computed from the set of files that contained the issue: `new`, `ongoing`, `back` or `quiet`.

When a file brings a signature not seen before, a small set of **explicit rules** is tried. Each rule requires the same `crashed` flag, and a rule matches only when its winner beats the runner-up by a margin.
- **Renamed throw site**: same type and template, a similar class/method name (IDF-weighted token overlap ≥ 0.2), and the same direct caller class.
  - Example: `DraftStore.autosave` → `DraftRepository.persistDraft`.
- **Same app call path**: both thrown from app code, with an identical normalised app path of ≥ 2 frames, but a different type or message.
  - Example: `NullPointerException` → `IllegalArgumentException: Required value was null` in `SyncWorker.mergeRemote`.
  - Library-thrown changes (`SocketTimeout` vs `UnknownHost`) are not merged.
- **Variant message**: same location, and templates of equal length differing in ≤ ¼ of their words.
- **Delegation changed**: a rename made the top frame start or stop looking like an accessor.

Candidate issues come from an inverted index (app class → issues), so matching does not scan every issue.

**Rejected:**
- **A global similarity threshold.** One number cannot tell a rename from two bugs in one class.
- **Retroactive merging.** It would make IDs that a developer has already seen disappear.

**Evidence:**
- Package moves, extract-method changes and lambda renumbering need no rule at all: the signature uses the simple class name and drops synthetic suffixes.
- On the real weeks, the two changes described above are matched, and the 3 genuinely new features become new issues. The result is 40 issues, each inspected.
- The assignment's A/B table, ThemeManager (`new, quiet, back, ongoing`) and ExifReader are pinned by tests.
- On held-out synthetic apps, identity is kept for 120/123 release changes (renamed class 13/14, renamed method 37/38, type change 2/3, all others complete).

## 4. Scale (×1000)

Measured with `tools/bench.py` (a real week repeated with new IDs, Windows laptop, Python 3.14):

| | reports/s | memory |
|---|---|---|
| first version: a file's reports held until grouping | 4,900 | **9.7 KB per report** → ~53 GB at 1000× (5.5M reports, 11 GB file): **this broke first** |
| now: stream; keep one slotted 6-field ref per report and one example trace per signature; cache frame parsing | **11,700** | peak 93 MB flat to 40×; **≈380 B per report kept** → ~2 GB at 1000× |

The number of issues is not a problem: 34 → 1,360 synthetic issues keeps about 15.8k reports/s.

**What breaks next at 1000×:**
1. **RAM**, from the in-memory seen-ID set and report refs (~2 GB). The fix is to keep these only in SQLite, where they already exist with a unique index, and query them.
2. **Time**: about 8 minutes per file on one core. Parsing blocks is independent, so it could be split across processes, with grouping merged afterwards.

Persistence costs 3 MB for the four real weeks and restores in 0.07 s. One transaction per file means a crash loses at most that file.
