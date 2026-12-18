# Experiments log

Running log of every approach tried: what was measured, the numbers, and the conclusion.
Numbers come from `tools/evaluate.py` (labelled sample) and `tools/synth_eval.py` (synthetic apps)
unless stated otherwise.

## Phase 1: Data exploration (`tools/explore.py`)

### Input format and messiness
| Finding | Count / example | Consequence for design |
|---|---|---|
| All files UTF-8, LF, no BOM, no NUL | all 5 files | Still decode with `errors="replace"`, strip BOM, accept CRLF: hidden data may differ |
| Exact duplicate blocks, 1–5 blocks apart | 54–76 per weekly file | ID-based duplicate detection |
| **Same ID, different content**: first copy truncated mid-field, full copy later (or vice versa) | ~13 per file, e.g. `r_2752932b` ends at `de` | **Only valid reports claim an ID**, otherwise the full copy would be wrongly discarded as a duplicate |
| Truncated field lines (`de`, `rel`, `devic`, `device: Redmi Not`) | ~2–6 per file | A truncated report lacks required fields → invalid |
| Bad timestamps: `yesterday`, `2`, `2026-11-03T16:24:0`, `2026-13-45T99:00:00Z` | ~5 per file | Time must actually parse as a calendar timestamp, else invalid |
| Planted traps (all at `T23:00:00Z`): empty-ID headers `=== report  ===`, header with no trace, HTML `502 Bad Gateway` as the trace, `java.io.IOException: closed` with no frames | 6 per file; the empty-ID ones repeat across all 4 files | Header ID must be non-empty; a trace needs an exception line **and** at least one `at` frame |
| Missing `user` (or `user:` empty) | 62–95 per file | Valid; counts toward reports, not users |
| Missing `device` / `crashed` / `release` | 5–15 each per file | Invalid (spec lists them as required) |
| Odd release strings (`4`, `4.3`) | rare | Release is free text; only non-empty is required |
| Multi-line exception messages (a JSON body line before the first `at`) | ~200+ per file from week 2 | Trace parser must join continuation lines into the message |
| `Suppressed:` blocks | 60 across files (issue-05) | Suppressed exceptions are **not** the cause; never unwrap into them |
| `Caused by:` chains up to 5 deep, `... N more` | common | Unwrap to the root cause, but app frames may live in an outer link |
| Cross-file duplicate IDs | none apart from empty-ID traps | Still supported (state persists across files) |

### How traces vary inside one labelled issue (37 issues, 500 reports)
* Line numbers vary freely (not shown above; stripped).
* **issue-14**: top frame `EntryDao_Impl.update` vs `.insert`, and caller `EditorViewModel` vs `SyncWorker`: one issue. Common part: class `EntryDao_Impl` then `EntryRepository.save`.
* **issue-29**: OOM thrown in `ImageLoader.readAll` / `.decode` / `.scale`: one issue, same class.
* **issue-09 vs issue-10**: identical exception, message and top frame `BaseFragment.getBinding`; they differ only in the **caller** (`ProfileFragment.onDestroyView` vs `SearchFragment.onResume`). Two issues.
* **issue-17 vs 35**, **20 vs 34**: share three app frames; differ at the 4th app frame and in message shape (`Text '…T…'` vs `Text '…/…/…'`; URL path `/me` vs `/entries`).
* **issue-30 vs 32**: same top frame `ReminderScheduler.schedule`, different exception type and caller.
* **issue-18, 25, 28**: no app frames in any chain link (Moshi, TransactionTooLarge, RecyclerView). Need a fallback signature.
* Messages carry variable data: UUIDs, numbers, quoted keys (`Key "tag-work"`), enum names (`Unknown entry type: VIDEO`), file paths, URLs with query strings.
* In this sample, `crashed` is constant within every issue.

### How code changes across releases (weeks 1–4: 4.1.0 → 4.4.0)
* **Rename/move**: `editor.DraftStore.autosave` → `editor.DraftRepository.persistDraft`, and lambda `EditorViewModel$onTextChanged$1` → `$2` (4.3.0). Same message template `Draft <uuid> already committed`.
* **Extract method**: `FeedAdapter.bindAuthor` inserted above `FeedAdapter.bindEntry` (4.3.0).
* **Exception type change**: `SyncWorker.mergeRemote` throws `NullPointerException` up to 4.2.0, `IllegalArgumentException: Required value was null.` from 4.3.0; identical app stack.
* **Regressions**: `ExifReader.readOrientation` absent in 4.2.0, back in 4.3.0; `ThemeManager.apply` absent in 4.2–4.3, back in 4.4.0 → these must show status `back`.

### Quick fingerprint check (pairwise, whole labelled sample; formalised in Phase 3)
| Fingerprint | clusters (truth 37) | P | R | F1 |
|---|---|---|---|---|
| hash of full trace | 345 | 1.000 | 0.164 | 0.282 |
| root type + top-1 app frame | 37 | 0.940 | 0.872 | 0.905 |
| root type + top-2 app frames | 39 | 0.960 | 0.872 | 0.914 |
| root type + first 2 distinct app **classes** | 37 | 0.965 | 0.998 | 0.981 |
| … + crude message template | 50 | 0.996 | 0.978 | 0.987 |

**Conclusion:** collapsing consecutive same-class frames is the single biggest win (fixes 14, 29 and the
extract-method refactor). The remaining errors are merges (17/35, 20/34) that need either the message
template or one more level of caller. Both are explored in Phase 4.

## Phase 2: Parser

Rules (documented as assumptions in README):
* Valid = header with a non-empty, whitespace-free ID + `time` that parses as a real ISO-8601 calendar time
  (naive times assumed UTC, offsets converted to UTC) + non-empty `release`, `device` + `crashed` in
  yes/no (also true/false/1/0, any case) + a trace with an exception line **and** at least one `at` frame.
* `user` missing, empty, `null`, `none`, `-` → no user (report still valid).
* **Only valid reports claim an ID.** A later valid report with an already-claimed ID is a duplicate.
* Unknown extra fields are ignored; garbled field lines are skipped (the report is then usually invalid
  because a required field is missing).
* Streamed block by block; lines capped at 10k chars and blocks at 5k lines to bound memory on garbage.

Measured on the real files (added / duplicate / invalid):

| File | blocks | added | duplicate | invalid |
|---|---|---|---|---|
| week1 | 5598 | 5525 | 54 | 19 |
| week2 | 6365 | 6275 | 71 | 19 |
| week3 | 6343 | 6272 | 52 | 19 |
| week4 | 6433 | 6338 | 76 | 19 |

Rejected alternative: "any ID already read is a duplicate" (also counting invalid blocks). On week 1 this
would discard 13 complete reports whose truncated copy came first; the spec says a *valid* report whose ID
was read is a duplicate, and the truncated copy is not a report we can use.

Speed: ~0.6 s per 12 MB weekly file (parse + validate). Fuzz test: 25 rounds × 300 random corruptions of
the real week-1 file never raise.

## Phase 3: Evaluation harness and baselines (`tools/evaluate.py`)

Metrics: pairwise P/R/F1 (P falls when issues are merged, R when an issue is split), B-cubed F1
(less dominated by the big issues) and ARI. Split: within each issue, reports sorted by ID alternate
between *tune* (260) and *validate* (240), so both halves contain every issue, including the
confusable pairs. Decisions are made on *tune* only; *validate* is checked afterwards.

| Strategy (all 500) | groups (truth 37) | pair P | pair R | pair F1 | B3 F1 | ARI |
|---|---|---|---|---|---|---|
| full-trace hash | 345 | 1.000 | 0.164 | 0.282 | 0.317 | 0.270 |
| top frame (no line no.) | 36 | 0.934 | 0.872 | 0.902 | 0.921 | 0.897 |
| type + raw message | 222 | 0.930 | 0.594 | 0.725 | 0.728 | 0.713 |
| type + digit-less message | 111 | 0.953 | 0.907 | 0.930 | 0.888 | 0.926 |

**Conclusion:** exact text over-splits (line numbers and variable values differ per report). The top frame
alone already gets 0.90, but merges issues that share a helper (09/10, 30/32) and splits issues whose
top frame varies (14, 29). Message-based keys depend heavily on how well variable values are removed.

## Phase 4a: Exact signature (`tools/sweep_signature.py`)

Signature = `[fatal] | root type | [message template] | first K app units`. A *unit* is a run of
consecutive app frames in the same top-level class, named by its simple class name.
App prefix inferred from data: `com.driftwood.` (no hardcoding; see `appframes.py`).

| Variant | tune groups | tune P | tune R | tune F1 | val P | val R | val F1 |
|---|---|---|---|---|---|---|---|
| frames K=1 (no class collapse) | 37 | .938 | .875 | .905 | .938 | .870 | .903 |
| frames K=2 (no class collapse) | 38 | .959 | .875 | .915 | .958 | .870 | .912 |
| units K=1 | 34 | .945 | 1.000 | .972 | .946 | 1.000 | .972 |
| units K=2 | 35 | .964 | 1.000 | .982 | .963 | 1.000 | .981 |
| units K=3 | 37 | .968 | .984 | .976 | .966 | .981 | .974 |
| units K=1 + template | 35 | .975 | 1.000 | .987 | .978 | 1.000 | .989 |
| units K=2 + template | 36 | .995 | 1.000 | .997 | .996 | 1.000 | .998 |
| units K=1 + template + fatal | 36 | .980 | 1.000 | .990 | .982 | 1.000 | .991 |
| units K=2 + template + fatal | 37 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| **units K=1 + template + fatal + accessor rule** | 37 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |

Error analysis that drove each step:
* No class collapse splits issue-14 (`EntryDao_Impl.update` vs `.insert`) and issue-29 (OOM in
  `ImageLoader.readAll/decode/scale`). Collapsing to class units fixes both: recall goes to 1.000.
* K=1 merges 09/10 (`BaseFragment.getBinding` called by two Fragments), 20/34 (`ApiException.from` for
  `/me` vs `/entries`) and 17/35 (`Dates.parseInstant` reached from sync vs backup import).
  * The message template separates 20/34: the URL path is kept, the query values are dropped.
  * `fatal` separates 17/35: one is caught (`crashed: no`), one crashes. Crashlytics also tracks fatal
    and non-fatal issues separately: a handled error and a crash need different fixes.
  * The **accessor rule** separates 09/10. When the top app frame is only an accessor or precondition
    helper (`get*/set*/is*/has*/require*/check*`) or lives in a `Base*`/`Abstract*` class, the caller
    unit is added. The mistake is the caller's (reading `binding` after `onDestroyView`).
* K=3 splits issue-14 again (`EditorViewModel` vs `SyncWorker` as callers of `EntryRepository.save`).
* K=2 vs K=1+accessor tie on the stratified halves. On the full set, K=2 splits issue-37 (a
  `ConcurrentModificationException` in `EntryCache.prune`, reached from `FeedViewModel` and
  `SyncWorker`), while K=1+accessor does not. **Chosen: K=1 + template + fatal + accessor rule**: the
  throw-site class identifies the bug, unless that class only delegates.
* Bug found on the way: the template was cut at 300 raw characters. Because numbers vary in length, the
  cut fell at different points, and long RecyclerView messages split issue-28. Fix: normalise first,
  then cut the template to 150 characters.
* Bug found on the way: placeholder text (`<UUID>`) was rewritten by later rules (`<<C>>`). Fix: park
  each placeholder as an opaque private-use character until all rules have run.

Caveat: these rules were designed while looking at this sample, so 1.000 here is optimistic.
Generalisation is measured on synthetic apps (Phase 4b) and by spot checks on weeks 2–4.

## Phase 4b: Issue tracker and fuzzy matching across releases

Pipeline per file: classify → group by exact signature → groups processed largest first →
exact alias match → else fuzzy rule (with a margin over the runner-up) → else new issue.

Rules (`matcher.py`), all gated on the same fatal flag:
* **R1 renamed throw site**: same type and template; throw-site class/method names similar
  (IDF-weighted token overlap ≥ 0.2); the direct caller is the same class.
* **R2 same call path**: both thrown by app code; identical normalised app path (≥ 2 frames); type or
  message may differ (`!!` → `requireNotNull`). Library-thrown type changes are *not* merged
  (`SocketTimeoutException` vs `UnknownHostException` are different failures).
* **R3 variant message**: same type, identical app path (or identical platform frames when there are no
  app frames), and templates of equal length that differ only in a few plain words.
* Candidates come from an inverted index (app class → issues), not a scan over all issues.

Spot check on the unlabelled weeks 2–4 (every fuzzy decision and every new issue inspected by hand):

| Week | new issues | fuzzy matches | verdict |
|---|---|---|---|
| 2 | VoiceRecorder.start (new 4.3.0 code), SubscriptionPricing.parse (new 4.3.0 code) | R1: `DraftRepository.persistDraft` → ISS `DraftStore.autosave`; R2: `IAE Required value was null` → ISS `NPE in SyncWorker.mergeRemote` | all correct |
| 3 | PdfExporter.loadFonts (new export feature; `Typography.load` still occurs separately) | – | correct |
| 4 | none (before R3: a 1-report duplicate of the RecyclerView issue) | – | fixed |

Week-4 finding: a Java identity hash with no digit (`ViewHolder{accdcfc`) escaped the hex rule and created
a 1-report issue. Fixes: (a) hex after `@`/`{` is an identity hash; (b) R3 as a general safety net
for message values that no regex anticipates. Labelled sample after these changes: F1 still 1.000.

Final cumulative result on weeks 1–4: 40 issues (37 in week 1 + 3 genuinely new).

## Phase 4c: Generalisation on synthetic apps (`tools/synth.py`, `tools/synth_eval.py`)

The generator builds apps that share nothing with the sample app: random package
(`net.basalt.fit`, `io.acme.reader`…), class names from noun × role pools, 17 exception families
(including an app-specific `HttpException` and messages with lowercase variable words), patterns
taken from the labelled evidence (plain, multi-site, multi-caller, accessor pairs, helper pairs,
framework-only, deep cause chains) **plus one adversarial pattern** (`hard_pair`: two issues with the
same helper, message and fatality, differing only in caller). Release changes: class rename, method
rename, package move, lambda renumbering, extract-method, NPE→IAE, newly wrapped. Mess: duplicates,
truncated-then-full copies, bad timestamps, garbage, shuffled fields, CRLF in one file, BOM in another.
Score = pairwise/B3 over the cumulative issue assignment after 4 weekly files (1500 reports each).

| Step | mean pair F1 (seeds 1–8) | B3 F1 | notes |
|---|---|---|---|
| first run | 0.961 | 0.971 | merges: hard_pair 18, framework_only 9; 16 "plain" splits |
| generator fix: framework-only issues distinct (identical traces can't be separated by anyone) | – | – | |
| R3 relaxed to "same signature location" + R4 delegation-changed + no lowercase-word fragmentation | 0.974 | 0.985 | |
| reports cut off mid-frame are invalid ("truncated stack trace") | **0.975** | **0.985** | only hard_pair merges + 1 split remain |
| same, K=2 instead of K=1+accessor (matcher using the same config) | 0.944 | 0.961 | 26 multi-caller splits, release identity drops |
| **held-out seeds 101–112, final** | **0.998** | **0.996** | release identity 120/123 |

Findings worth keeping:
* **Lowercase variable words** (`No value for status`, `Unknown mood: sad`) can't be caught by any
  regex without also destroying real distinctions. R3 handles them: the same signature location plus
  templates of equal length that differ in ≤ ¼ of tokens, all plain words. URL and path placeholders
  never count as "plain", so `/me` vs `/entries` stays apart.
* **Renames crossing the accessor rule** (`validateRoute` → `checkRoute`) changed the signature depth.
  R4 handles them.
* **Reports cut off inside the trace** created one-report junk issues. Treating them as invalid is
  consistent with the real data, where truncated copies are invalid and the complete copy with the same ID
  is kept. No real report ends mid-frame (checked on all 4 weeks), so nothing legitimate is lost.
* **Bug found**: R3 compared locations with the default config, which silently undid K=2 in experiments.
  The matcher now receives the session's config.
* **Determinism**: identical assignments under `PYTHONHASHSEED` 1/2/3.

Known limitation (by design): `hard_pair`. Two different bugs thrown from the same non-accessor helper,
with the same exception, message and fatality, differing only in the caller, are merged. The
alternative (K=2) splits every bug that is reached from two callers, which is more common both in the
labelled data (issue-14, issue-37) and in the synthetic mix.

## Phase 5: Identity and lifecycle

* IDs `ISS-0001…` are assigned at creation, in a deterministic order (largest group first, ties by
  signature text). They are never renumbered, reused or merged. Each issue keeps all its signatures as aliases.
* Status comes from the set of file indexes with valid, non-duplicate reports. Every processed file is a
  week, including an empty one (all issues `quiet`). Re-importing identical content is refused
  (SHA-256); `--force` processes it as a new week, where every report is a duplicate.
* Verified with the exact A/B table from the assignment (new/ongoing/quiet/back) and on the real files:
  `ThemeManager.apply` (171 / 0 / 234 / 396 reports per week) is `new, quiet, back, ongoing`.
* My own expectation was wrong once: I assumed ExifReader would be `quiet` in week 2 because release
  4.2.0 doesn't contain it. But release 4.3.0, which does, already ships in week 2 (179 reports). Status
  is per *file*, so it is correctly `ongoing`. The test now states the grep counts it relies on.

## Phase 6: Ranking

Measured on week 4 of the real data (all 40 issues):

| Measure | What happens | Verdict |
|---|---|---|
| reports in current file | ISS `MoodWidgetRenderer.render` ranks **#2** with 886 reports, from only **2 users** (443 reports/user; median issue ≈ 1.03) | rejected: one crash-looping device outweighs hundreds of people |
| distinct users, all time | `Socket closed` ranks #4 with 877 users, though only 134 users are hit this week | rejected: rewards the past, not "right now" |
| **distinct users in current file × severity (crash 1.0, caught 0.5)** | crash loop drops to the bottom; big current crashes lead; caught errors rank below crashes of half their reach | **chosen** |

Tie-breaks: current reports → all-time users → older ID. Quiet issues go last (they hurt nobody this
week), ordered by all-time users. The 0.5 weight is a judgement call, not something fitted to data. It
is a single named constant, and the tests pin its arithmetic (15 caught users < 10 crash users < 30
caught users).

## Phase 7: Output and CLI

* After every file the CLI prints (1) a processing summary: reports added, duplicates, invalid with
  reasons, issue counts by status, and which changed-code signatures were matched to existing issues;
  then (2) the ranked list. Each issue gets two lines: a stats row (ID, status, crash/caught, users and
  reports this file, all-time users and reports, first/last seen, releases) and the title.
* `show <ID>` adds per-file counts, the importance arithmetic, all signatures (aliases) and an example
  trace. `reports <ID>` lists every report (first 50 unless `--all`).
* End to end on weeks 1–4: the summaries match the Phase 2 reconciliation. ISS-0006 shows both its
  `DraftStore` and `DraftRepository` signatures. Re-loading week 4 is refused.
* A defect found by running it: the `…` ellipsis printed as `?`/`�` on the default Windows console
  (cp1252). Titles now use ASCII `...`, and stdout is reconfigured with `errors="replace"`, so no
  character in a report can crash the output.

## Phase 8: Scale

Benchmark (`tools/bench.py`): week 1 repeated N times with rewritten report IDs and user IDs, loaded
as one file into a fresh session. Windows 11 laptop, Python 3.14, one process.

| Version | Throughput | Memory |
|---|---|---|
| Phase 7 (all valid `Report`s of a file kept until grouping) | 4,900 reports/s, linear | **9.7 KB per report** at peak (tracemalloc; 261 MB at 5×) |
| + streaming grouping: each report reduced to its signature and a slotted `ReportRef` while parsing; one example trace per signature; repeated user/release/device strings shared | 6,100 reports/s | peak 93 MB, flat from 5× to 40× (bounded by the prefix-inference sample); **~380 bytes per report kept** |
| + bounded `lru_cache` on frame parsing, frame keys and package prefixes (frames repeat across reports) | **11,700 reports/s** | unchanged |

**What breaks first at 1000× (5.5M reports, 11 GB per file):** memory went first. The old design
needed about 53 GB, so it would fail. Now about 2 GB stays resident: the seen-report-ID set plus one
`ReportRef` and the user-set entries per report. A file takes about 8 minutes. Time was profiled after
the fixes and is spread across line parsing (block splitting, trace parsing, templating), with no hotspot left.

**Issue count axis:** the replicated benchmark keeps 37 issues. A synthetic app with 34 → 1,360
issues stays at about 15.8k reports/s, so the matcher's blocking index keeps fuzzy matching from
growing with the number of issues.

**Not done (documented in DESIGN.md):** keeping report refs and seen IDs on disk instead of in RAM,
and parallel parsing. Both are only needed far beyond 1000×. The prefix sample (10,000 reports) is
bigger than any supplied week, so results on the given data are identical. A test checks that a
200-report sample learns the same prefixes on week 1.

## Phase 9: Persistence (SQLite)

* Stored: files (name, sha256), each issue's fixed fields (ID, title, fatal, example trace), every
  signature in attachment order with its features (JSON), and one row per grouped report.
  Not stored: anything derivable. Counts, users, releases, first/last seen and status are rebuilt on
  start by replaying rows through the same `add_report` / `Matcher.add` code, so restored state equals
  the original by construction.
* Every file is written in one transaction after it is fully processed, so a crash mid-file loses
  only that file.
* Evidence: `tests/test_store.py`. Restarting between every file gives a snapshot identical to one
  uninterrupted run, both on synthetic files and on all four real weeks. That covers every issue
  field, every report ref, the seen IDs and the prefixes. After a restart the
  DraftStore→DraftRepository rename is still fuzzy-matched, so the matcher's state survives too.
  Duplicates and re-imports are still detected across runs.
* Cost on the real data (4 weeks, 24,410 reports): 3.0 MB database, restore in 0.07 s.
* CLI: state lives in `crashcat.db` (`--db PATH`). `--fresh` and `reset` clear it; `--no-db` keeps
  state in memory only.

## Phase 10: Docs and clean-machine check

* Re-ran every quoted number on the final code: labelled F1 1.000 (validate half 1.000); held-out
  synthetic seeds 101–112 F1 0.998, B3 0.996, release identity 120/123; seeds 1–8 F1 0.975.
* Minimum version verified rather than assumed: the full suite (147 tests) passes on Python 3.10.22
  (uv-managed interpreter) as well as on 3.14.4. The package also installs and runs with
  `python -m crashcat` from outside the repo.
* `run.py` (no install) and `tools/get_data.py` (ZIP → `data/`, standard library only) keep the
  reviewer's setup to: install Python, clone, extract data, run. Every command in README and
  docs/RECORDING.md was run as written.

## Phase 11: Review fixes and adversarial evaluation

Prompted by an external review. Every number below comes from a script in `tools/` or a test.

### Parser
* **Unqualified exception names without a blank separator.** A trace line `IllegalStateException: Invalid state`
  directly after the fields was read as a `key: value` field, so the report was rejected ("trace has no
  exception line"). With the blank line it already worked. Fix: known fields (`time, release, device,
  crashed, user`) are always fields; any other line starts the trace if it parses as an exception header
  and either its type is dotted, it is named like an exception (`…Exception/Error/Throwable/Failure`), or
  the next line is an `at` frame. Unknown fields (`os: Android 14`) stay fields. Tested for IOException,
  IllegalStateException, custom types with and without the usual suffix, and qualified names, each with
  and without the blank line. Real-week counts are unchanged.
* **Time-zone offsets** were only checked as a total (`+12:99` = 13h39m was accepted). Hours (≤ 14) and
  minutes (≤ 59) are now checked separately, and nothing beyond ±14:00 is allowed.

### Adversarial grouping scenarios (`python tools/adversarial.py`, pinned by `tests/test_adversarial.py`)

Hand-built scenarios with known truth, processed week by week through a Session. *False merges*: per
predicted issue, distinct true issues in it − 1. *False splits*: per true issue, predicted issues it
spans − 1. The first run found **6 wrong of 16**: 5 false merges and 2 false splits. The causes and fixes:

| Finding | Cause | Fix |
|---|---|---|
| rename with an unchanged caller was split | short hex IDs (`Draft 9d1c`) gave the template `Draft <n>d<n>c`, so templates differed | any word mixing letters and digits is a value (`<n>`); decimals with units (`30.5s`) too |
| `ProfileLoader.load` and `ProfileSaver.save` (same caller) were merged by the rename rule | name similarity ("Profile") is not proof of a rename | **R1 is refused when both signatures have reports from a common release**: one build cannot contain a class under both its old and new name. R4 is exempt, because its class is unchanged. |
| a new class equally similar to two issues was merged | it followed from the previous merge | fixed by the same rule; the margin now keeps it separate |

The final table (20 scenarios, including the 4 package-root scenarios below):

| Scenario | Expected grouping | true | predicted | false merges | false splits | result |
|---|---|---|---|---|---|---|
| same helper, different messages | 2 issues | 2 | 2 | 0 | 0 | correct |
| same helper, same message, different callers | 2 issues | 2 | 1 | 1 | 0 | known limitation |
| accessor helper, different callers | 2 issues | 2 | 2 | 0 | 0 | correct |
| similar class names, different code (same week / next week) | 2 issues | 2 | 2 | 0 | 0 | correct (both) |
| rename, caller unchanged | 1 issue | 1 | 1 | 0 | 0 | correct |
| rename, caller also renamed | 1 issue | 1 | 2 | 0 | 1 | known limitation |
| type + message change, same app path / different path | 1 / 2 issues | – | – | 0 | 0 | correct (both) |
| library exception vs app exception, same app frame | 2 issues | 2 | 2 | 0 | 0 | correct |
| library exception type change, same app frame | 2 issues | 2 | 2 | 0 | 0 | correct |
| two equally plausible candidates | 3 issues | 3 | 3 | 0 | 0 | correct |
| same crash newly wrapped | 1 issue | 1 | 1 | 0 | 0 | correct |
| new build: line numbers, lambdas, package move | 1 issue | 1 | 1 | 0 | 0 | correct |
| variable values in message (enum, id, path) | 2 issues | 2 | 2 | 0 | 0 | correct |
| same throw site, crash vs caught | 2 issues | 2 | 2 | 0 | 0 | correct |
| module under its own package root (40% / 10% of reports) | 2 issues inside it | 7 | 7 | 0 | 0 | correct (both) |
| unlisted library throws for two features (40% / 10%) | 2 issues | 7 | 7 | 0 | 0 | correct (both) |
| **total** | | | | **1** | **1** | **18/20** |

The two limitations are deliberate trade-offs (DESIGN.md §1 and §3). Labelled F1 (1.000), real weeks
(40 issues) and synthetic scores (seeds 1–8: 0.975; held-out 101–112: 0.998, identity 120/123) are
unchanged after every fix.

### App package detection

The concern was a module under a *different* package root, or an unlisted library that dominates the
traces. The relative-coverage threshold alone cannot handle both (`tools/adversarial.py`, last 4
scenarios, false merges at each threshold):

| threshold | module 40% | module 10% | unlisted lib 40% | unlisted lib 10% |
|---|---|---|---|---|
| 0.25 (before) | 0 | 1 | 1 | 0 |
| 0.05 | 0 | 0 | 1 | 1 |
| **0.05 + root-crossing rule** | **0** | **0** | **0** | **0** |
| 0.25 + root-crossing rule | 0 | 1 | 0 | 0 |

**Root-crossing rule.** When the top app unit and its caller come from different learned roots
(`io.notekit…Uploader` called by `com.acme…SyncWorker`), the caller joins the location, as with an
accessor. The code behind a package boundary is shared, so the caller says which use failed. This makes
counting an unlisted library as app code harmless, so the threshold could drop to 0.05 and small modules
are found. Cost: one bug inside a separate-root module reached from two callers is split (the cheaper
error). No change on single-root apps, which covers the supplied data and every synthetic app.

Also fixed:
* Capitalised packages (`com.Acme.App`) produced the prefix `com.`, which claimed `com.android.*`
  frames. Now two segments are taken whenever a class and method follow.
* Platform frames are never app code, and library frames only when the app itself lives in that
  namespace.

Tests: `tests/test_appframes.py`.

### Persistence
* **Interrupted import** (Ctrl-C or a read error mid-file) left the IDs read so far marked as seen, so
  reloading the file reported them as duplicates. IDs are now collected apart and committed only after
  the whole file was read.
* **A failed save** rolled the database back but left memory ahead of it. Memory is now rebuilt from
  the database.
* **A corrupted state file** stopped even `--fresh`: on Windows, the failed connection kept the file
  locked. It is now closed on failure, and `--fresh` replaces the file.

### Scale: many issues and the matcher's worst case (`python tools/bench.py --issues … / --hot-class …`)

| benchmark | before | after |
|---|---|---|
| synthetic app, 10,000 issue specs → 2,042 issues, 200k reports, 2 weeks | 8,300 reports/s | 9,400 reports/s |
| **4,000 issues thrown from one shared class** (week 1 / week 2) | 14.5 s / **40.8 s** (quadratic) | 0.52 s / 0.38 s (linear) |

Blocking used to be by app class, so every new signature was scored against every issue in its throw-site
class. Now each rule contributes a key made of what it requires to be equal:
* R1/R4: type + template;
* R2: the app path;
* R3: type + location + template word count.

These are exact necessary conditions, so results are identical; only comparisons that could never match
are skipped. A test pins it: 1,000 issues in one class give 1 candidate.

### CI
`.github/workflows/tests.yml` runs the suite on Ubuntu, Windows and macOS × Python 3.10, 3.12 and 3.14,
fetching the sample data from the assignment repository so the data-dependent tests run too.

### Why not conventional stack hashing (`python tools/evaluate.py data/labelled-sample.txt`)
A new baseline hashes the exception types plus every frame's `class.method`, with no line numbers and no
messages. It scores 85 groups for 37 issues, P 1.000, R 0.692, **F1 0.818**, against 0.282 for raw text
and 1.000 for crashcat. 15 of the 37 issues are split. In 47 of the 48 split pairs the stacks differ in
depth: the same throw site is reached through different callers or entry points. Across releases, every
synthetic change type (rename, package move, lambda renumbering, extract-method, new wrapper) changes
the frame list, and therefore the hash, by construction.
