# Design

Evidence (full log in `EXPERIMENTS.md`):
- the labelled sample, split into *tune* and *validate* halves, with rules chosen on *tune*;
- hand inspection of weeks 1–4;
- synthetic apps from other domains (`tools/synth.py`), with seeds **101–112 held out**;
- 20 adversarial scenarios (`tools/adversarial.py`).

## 1. Same issue

**Chosen.** Two reports are the same issue when their signatures are equal:

`crashed | root exception type | message template | location`

- **Root**: the innermost `Caused by`. `Suppressed` is never the cause, and `... N more` frames are restored.
- **Location**: the first *app* class walking out from the throw. Consecutive same-class frames count as one unit, and line numbers, `$1`/lambda suffixes and packages are dropped. The caller's class is added in two cases, because then the caller identifies the bug:
  - the class only delegates (`get*/is*/require*/check*`, `Base*`);
  - the call crosses into another package root (a module or library).
- **App code**: package prefixes learned from the data, with **no app names hardcoded**. Platform and known-library packages are excluded; any other prefix reaching 5% of the top prefix's coverage counts.
- **Template**: variable values become placeholders: numbers, IDs, hashes, UUIDs, quoted text, file names, URL query values. Hosts and paths are kept, because `/me` and `/entries` are different failures.
- **No app frame**: the location is the top 3 platform frames.

**Why not stack-trace hashing?** Exact hashing has high precision but poor recall, because the same bug produces many different stacks:
- line numbers change with every build;
- the same throw site is reached through different callers and entry points;
- a release renumbers lambdas, extracts a method, moves a package or wraps the exception in another.

Removing line numbers is not enough. On the labelled sample, a line-free stack hash still splits **15 of 37 issues**, and 47 of 48 of those splits are callers or entry points below the bug. Every release change listed above alters the hash, so the issue would get a new ID. The staged approach instead:
1. finds the root cause;
2. normalises away build noise;
3. keys on what identifies the bug: its throw site and what failed;
4. handles deliberate code changes with explicit rules (§3).

| Labelled sample (500 reports, 37 issues) | groups | pair P | pair R | pair F1 |
|---|---|---|---|---|
| hash of whole trace text | 345 | 1.000 | 0.164 | 0.282 |
| stack hash without line numbers | 85 | 1.000 | 0.692 | 0.818 |
| top frame | 36 | 0.934 | 0.872 | 0.902 |
| **crashcat** (validate half / all) | 36 / 37 | 1.000 | 1.000 | **1.000** |
| **crashcat**, 12 held-out synthetic apps | – | – | – | **0.998** |

**Adversarial check:** 18 of 20 scenarios are correct. The scenarios cover similar class names, competing candidates, library vs app exceptions and other package roots. The two failures are the limitations below. They also found four bugs the other evaluations missed; all are fixed.

**Rejected:**
- **Two caller levels (K=2).** One bug reached from two callers splits; synthetic F1 falls to 0.944.
- **Ignoring `crashed`.** That merges a crash with a handled error that needs a different fix.

**Limitation.** Two bugs in one non-delegating helper, with the same exception and message, differing only by caller, are merged. This is the price of not splitting multi-caller bugs, which are more common.

## 2. Importance

**Chosen.** Issues are ranked by **distinct users in the latest file × severity**, where a crash counts 1.0 and a caught error 0.5. Ties are broken by reports in the latest file, then all-time users, then ID. `quiet` issues go last. Reports without a user ID count as reports but not as people. `show` prints the arithmetic.

| Measure (week 4) | Effect | Verdict |
|---|---|---|
| reports this week | `MoodWidgetRenderer` ranks **#2** on 886 reports from **2 users** (a crash loop; the median is ≈1.03 reports per user) | rejected |
| users, all time | `Socket closed` ranks #4 on 877 past users, with 134 this week | rejected |
| **users this week × severity** | the crash loop drops to #35; the widest current crashes lead | **chosen** |

The 0.5 weight is a judgement, not fitted to data.

## 3. Identity across releases

**Chosen.**
- An issue gets a sequential ID (`ISS-0001`) and keeps every signature it has ever matched, so old releases keep matching exactly.
- Nothing is merged or renumbered retroactively.
- Status comes from the files that contained the issue.
- Package moves, lambda renumbering, extract-method changes and new wrappers need no rule: they don't change the signature.

A new signature is then tried against explicit rules. Each rule needs the same `crashed` flag, and the winner must beat the runner-up by a margin.
- **Renamed throw site**: same type and template, similar class or method names, and the same direct caller (`DraftStore.autosave` → `DraftRepository.persistDraft`). It is *refused* when both signatures already have reports from one release: a build cannot contain the old and new name of the same class. This stops `ProfileLoader` and `ProfileSaver` from merging.
- **Same app call path**: thrown by app code on an identical path of ≥ 2 frames, with a new type or message (NPE → `IllegalArgumentException: Required value was null`). Library-thrown changes (`SocketTimeout` vs `UnknownHost`) stay apart.
- **Variant message**: same location, and templates differing in ≤ ¼ of their words.
- **Delegation changed**: a rename made the top frame start or stop looking like an accessor.

**Rejected:**
- **A global similarity threshold.** One number cannot tell a rename from two bugs that share a name token.
- **Retroactive merges.** They would make IDs that people have already seen disappear.

**Evidence:**
- The real weeks give 40 issues, all inspected, with both code changes linked.
- The A/B table, ThemeManager (`new, quiet, back, ongoing`) and restart equivalence are pinned by tests.
- Held-out synthetic apps keep identity for 120/123 release changes.
- **Limitation:** if the class, the method *and* the caller are all renamed in one release, nothing is left to link them, so a new issue opens.

## 4. Scale (×1000)

`tools/bench.py` repeats a real week with new IDs (Windows laptop, Python 3.14):

| | reports/s | memory |
|---|---|---|
| first version (a file's reports held until grouping) | 4,900 | **9.7 KB/report** → ~53 GB at 1000× (5.5M reports): **this broke first** |
| now: stream, keep a slotted 6-field ref per report and one example per signature, cache frame parsing | **11,700** | peak 93 MB; **≈380 B/report kept** → ~2 GB at 1000× |

**Many issues.** 2,042 distinct synthetic issues run at 9,400 reports/s. The second limit found was the matcher. 4,000 issues thrown from one shared class took **41 s** for a file, because every new signature was scored against the whole class. Candidate blocking now uses keys built from exactly what each rule requires to be equal. The results are identical, and that case takes **0.4 s** and grows linearly.

**What breaks next at 1000×:**
1. **RAM** (~2 GB of seen IDs and report refs). These could live only in SQLite, which already stores them with a unique index.
2. **Time**: about 8 minutes per file on one core. Block parsing is independent and could use several processes.

State is 3 MB for the four real weeks and restores in 0.07 s. One transaction per file, committed only after the whole file is read, so an interrupted import changes nothing.
