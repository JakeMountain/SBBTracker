# Design and architecture review: tracker and simulator

Status: **approved 2026-12-08. Steps 1–5 shipped in 4.21.0; P13a, P7, P8, P10b, P11, P4 and P14 are on main
for 4.22.0. Left: P12 (code signing) and P13b. Section 7 tracks the details.** Written against v4.20.0 (`6ff5e51`, simulator `a4031a9`). A second, independent
review checked the proposals against the code; its changes to order, effort and scope are in section 5, and the
problems it found are in section 6.

The facts this review relies on (what the game logs, what's read off the screen, what the repo ships) are in
[data-sources.md](../data-sources.md).

## 1. What the application has to do

In order of importance:

1. **Follow every game with no setup.** It reads `Player.log` as the game writes it, survives game restarts,
   tracker restarts, mid-game starts and log rotation, and never double-counts a game.
2. **Show the right thing on the overlay, quickly.** That means the hovered opponent's last board, the next fight's
   odds within a second or two of the boards appearing, and hero stats at the pick.
3. **Keep the player's history safe**, and answer questions about it: per hero, per mode, and soon per unit
   (`docs/specs/unit-stats.md`).
4. **Keep the simulator accurate** as the revived game drifts from the 2022 card pool.
5. **Stay maintainable as a community project.** It should be cheap to contribute to, safe to release (every
   release auto-updates every user), and not depend on one person's machine.

## 2. How it works today

```
Player.log ──pygtail──► log_parser.run (thread)          LogThread (QThread)                SBBTracker (UI thread)
                         locals: inbrawl, hands,   Update  locals: states, combats,   Qt     player_ids, sim_results,
                         reveals, last_hero_card ───────►  match_data, game_mode ───────►  current_player ... ──► overlays
                                                                                    signals        │
                                                                                                   ├─► board_queue ─► SimulationThread ─► ProcessPool(simulate_brawl)
Win32 (rect, dpi, fg) ─► SBBWindowCheckThread ─────────────────────────────────────────────────────► OverlayWindow.set_rect
screen BitBlt ─────────► PortraitReader (thread, on hover) ─────────────────────────────────────────► OverlayWindow.places
                                                                           stats.csv (pandas) + matches/*.json ◄─ update_stats
```

What works well and should be kept:

- **Robustness has been earned.** Every thread loop catches and rate-limits its errors (`log_error_limited`, the
  capped excepthooks). Log rotation, unsaved offsets, mid-game starts and per-launch SessionId reuse are all
  handled and tested (`test_log_follow.py`, `test_session_health.py`).
- **Start-up and runtime cost have been measured and tuned**: a lazy matplotlib import, a persistent simulator
  pool, throttled redraws, hover polling only while it matters.
- **Pure modules are tested**, and the UI is tested offscreen. There are 181 tracker tests and 2823 simulator tests.
- `stats.csv` and `settings.json` are written atomically (`os.replace`), backups skip unreadable files, and settings
  have versioned migrations. (`matches/*.json` is not atomic and not backed up: see B8.)

## 3. Structural problems

These are the root causes behind most of the bugs fixed in 4.17–4.20.

### 3.1 Game state is spread over four places, in three threads

The state of one game lives in:

- the locals of `log_parser.run`: `inbrawl`, `updating_players`, `hands`, `reveals`, `last_hero_card`;
- the locals of `LogThread.run`: `states`, `combats`, `match_data`, `game_mode`, `bot_game`;
- attributes of `SBBTracker`: `player_ids`, `sim_results`, `current_player`;
- attributes of `OverlayWindow`: `places`, `player_places`, `player_gold`, `player_heroes`.

The streamer overlay keeps a copy of the `OverlayWindow` state, kept in step by hand-written forwarding calls.

So there's no single object that *is* the game. A rule like "which board does hovering slot 3 show" depends on four
places agreeing. A new game has to be reset in each of them (and was missed in some, more than once). Testing the
logic needs Qt, threads or a log file, and much of it can only be tested end to end.

### 3.2 One untyped object plays every role

`log_parser.Action` gets its attributes set dynamically by event type. The same instance is:

- a parsed log event;
- a board card, mutated: `.level` is set in `update_comp`, `.assumed` by `RevealedHands`;
- the simulator's input (`from_state` reads `.zone`, `.content_id`, `.cardattack` …);
- the painter's input (`BoardComp`).

Card names become ids late, in `replace_template_ids`, which deep-copies the whole board on every simulation. Typos
and missing attributes show up as `AttributeError` at run time, in another thread.

### 3.3 The simulator's input contract lives in the simulator but describes the tracker

`sbbbattlesim.from_state` duck-types the tracker's `Action` objects. A change to the tracker's parser can break the
simulator package, in another repo, and vice versa. Unknown card ids fall back silently: a character fights as
plain stats, and a treasure, spell or hero does nothing. No report says which cards in real games aren't
implemented. The 22 seen in recent logs were found by a one-off script during this review.

### 3.4 The card's name is the join key

The log names cards by English name without spaces. `CardFile.txt` maps that to an id, and the id picks the art
file and the simulator class. `CardFile.txt` handles the renames so far: Hermes' Sandals is still
`SBB_TREASURE_HERMES'BOOTS`. But a future rename breaks the lookup silently until the file is updated. Name lookup
is first-row-wins, and 9 names map to more than one id (Statue, Cat, Sheep …). Nothing checks which in-pool ids
have a simulator class. Of the 32 that don't, only one did something during a fight that the simulator missed
(Hermes' Magic Beans, now fixed; see data-sources.md). Two data sets need updating, in two repos, and neither checks
the other.

### 3.5 History storage doesn't fit the questions now being asked

The history is `stats.csv` (pandas) plus one JSON file per match, about 35 KB each. They aren't written
together, and the JSON can't be queried without loading every file. The unit-stats spec already needs a cache
for this (Part 2, "Performance"). Fight results, the most useful single fact for that spec and for simulator
accuracy, aren't stored at all.

### 3.6 Import-time side effects and process-global settings

Importing modules does work:

- `paths.py` creates folders;
- `asset_utils` parses the card file;
- `main_windows` reads and writes the `api_id` setting;
- `languages` picks a language.

`settings.get` writes defaults into a shared dict (`setdefault`), which three threads use, and `settings.save` can
serialize it while another thread adds a key. Tests work around this by redirecting `APPDATA` before any import
(`tests/__init__.py`).

### 3.7 The build depends on one machine

- **Card art** (`cards/`) isn't in git. A release can only be built where a copy exists.
- **The version** is in three files.
- **No CI.** Nothing runs the tests on a PR. The simulator suite had one failing test and one module that didn't
  import, and nobody had noticed. Both are fixed now.
- **The sim-accuracy harness** (`tools/simcheck`, `sim_accuracy.py`, `acc_report.py`) lives outside git.
- **Dependencies** are pinned to late-2021 versions (Python 3.10, PySide6 6.2 with its known multi-monitor DPI
  bug, PyInstaller 4.7, pandas 1.3, Pillow 8.3.2). Runtime, build, dev and unused packages are mixed in one
  `requirements.txt`. `opencv`, `filelock`, `psutil`, `PySocks`, `six` and `tqdm` aren't imported by the
  app. `opencv` is used only by the art script `resize.py`.

## 4. How I'd design it from scratch

This is the target to steer toward, not a rewrite to do in one go. Section 5 orders the steps.

```
sources                    core (no Qt, no threads)                       services                 views (Qt)
──────────                 ─────────────────────────                      ────────                 ──────────
LogTailer  ─► LogParser ─┐                                               ┌► SimService ──────────► overlay: odds
RecordFileReader ────────┼─► GameEvent stream ─► GameReducer ─► GameState┼► HistoryStore (SQLite) ► main window tabs
ScreenReader (portraits) ┘   (typed dataclasses)  (pure fold)   + domain  └► ShareService           overlay: boards,
WindowWatcher ─────────────────────────────────────────────────── events ───────────────────────► hovers, hero stats
```

1. **Typed events from a pure parser.** `parse_line(str) -> GameEvent | None`, with one frozen dataclass per event
   (`PlayerUpdate`, `CardCreated`, `FightStarted`, `FightResult`, `GameResults` …). Card names resolve to ids **here**,
   through one `CardCatalog`. No I/O, no state. Golden tests cover one line per event kind.
2. **One pure reducer owns the game.** `GameReducer.apply(event) -> list[DomainEvent]`. It owns everything in §3.1:
   phase, players, places and tie order, boards, your hand, revealed hands, fight results, mode. Each sub-tracker
   (`HandTracker`, `RevealedHands`, `GameIds`) becomes a field of it. Replaying a log becomes
   `reduce(apply, events)`, testable without threads or Qt. Restart recovery becomes "replay from the game's
   start", which is what `current_game_start` already does by hand.
3. **Sources are adapters.**
   - The log tailer keeps today's hardening.
   - A **record-file reader** produces the same events from `record_*.txt`. That backfills games played while the
     tracker was closed, which the game keeps indefinitely, and replaces the broken importer.
   - The portrait reader and window watcher emit events too, such as `PortraitOrderRead(generation, order)`, so tie
     order is reducer state, not overlay state.
4. **A documented simulator input schema.** The tracker builds plain `{"characters": [...], "treasures": [...], ...}`
   dicts, which is what `from_state` already produces. (`matches/*.json` stores the same shape, but with log names,
   level 0 and no tribes: see B2.) The simulator depends only
   on that schema and drops `from_state`. The simulator gains `coverage(ids) -> missing` and the tracker logs
   unimplemented cards per fight, so "the sim doesn't know X" becomes visible in-app and in shared logs.
5. **`SimService`.** It wraps today's pool. Requests are keyed by (game, round, generation), so stale results
   are dropped by key rather than by `comp_queue.empty()`. It also takes an optional seed for reproducible tests.
6. **SQLite history** (stdlib `sqlite3`, one file):
   - tables `matches`, `fights` (round, opponent, result, damage, odds) and `boards` (JSON);
   - matches and their fights in one transaction;
   - stats queries in SQL;
   - the unit-stats spec becomes a few queries with no cache layer;
   - CSV export kept.
   pandas stays only where graphs want DataFrames, or goes entirely, because these tables are small.
7. **Views subscribe; they don't hold state.** There's one overlay widget tree, rendered into two windows
   (game overlay and stream overlay), instead of a subclass kept in step by forwarding calls. The main window
   becomes a shell around tabs that read `GameState` and `HistoryStore`.
8. **A typed settings object with change signals.** It's injected rather than imported, and only the UI thread
   writes to it. The live-preview code (#12) gets simpler too.
9. **Platform seam.** All Win32 code (window, DPI, capture, hotkey, single-instance focus) goes behind one small
   interface, with a no-op implementation for tests and for Linux.

## 5. The plan, in order

Approved by Jake on 2026-12-08. This is the original P1–P14 list, re-ordered and re-sized after the second
review. Effort: S under a day, M a few days, L a week or more.

Order constraints the second review found:
- P9 before P7, because `from_state` duck-types `Action`.
- P2 together with P1.
- P10a before P7, P8 and P11, as a safety net for them.
- P6's art check after P10b.
- P12 after P10b.
- P4 after P6, P9 and an RNG seam.

| Step | Proposal | Scope, after the second review | Effort | Risk |
|---|---|---|---|---|
| 1 | **P1 CI** | GitHub Actions on `windows-latest`, running both suites with `QT_QPA_PLATFORM=offscreen`, the submodule checked out, and `pip install --no-deps ./sbbtracker/SBBBattleSim` **before** the tracker suite (the tracker imports the installed copy, B3). First commit the simulator fixes to the fork and bump the submodule pointer, or CI fails at once. Fix `release.sh` the same way: install the simulator before testing | S | Low |
| 1 | **P2 fixture logs** | A **new anonymizer**: redaction only hashes tickets and ids. It needs to map each name's 10-character reference and full name together, the 32-hex account ids, ServerIP and the final board in `{…}`. Then 2–3 committed games with golden outputs, plus a public `log_parser.replay(path)` for tests, tools and goldens (today `sim_accuracy.py` monkeypatches internals). Reuse the anonymizer for log sharing (B7) | M | Anonymization must be checked by a test that scans for every known pattern |
| 2 | **P3 fight results, plus saved boards** | Parse `BrawlComplete` into a result. It ends board gathering and is in **every** fight, the last included. **Save the board the simulator was given** (ids, hero level, tribes), built once on the log thread (B1, B2). Every game played now loses this for good | S–M | Low |
| 3 | **P10a beta channel and early update check** | A "beta updates" setting that also accepts GitHub pre-releases (`releases/latest` already skips them, updater.py:20). Start the update check **before** the main window is built, so a release that crashes at start-up can still update itself (B5). Users only gain it after one more update, so ship it early | S | Low |
| 4 | **P5 tools into repo** | `tools/simcheck`, `sim_accuracy.py`, `acc_report.py`, on top of `log_parser.replay` | S | Low |
| 4 | **P9 simulator input schema** | Freeze the dict schema with a `schema-version` field, and require `id` to be an `SBB_` id. Move board building into the tracker, and keep `from_state` as a shim (the simulator's `simulate()`, its tests and the tools use it) | S–M | Low |
| 5 | **P6 card catalog** | One name → id resolver, which handles the 9 names with more than one id on purpose; skins and renames in data, not code. A CI check: every in-pool id has a simulator class or is on a "no fight effect" list (data-sources.md has the current list). The art check comes after P10b | M | Low |
| 6 | **P13a record-file backfill, results only** | Endgame rows from `record_*.txt` (59 files on one machine, against 9 tracked games), building on `extract_endgame_stats_from_record_file`. **Dedupe hazard:** record files carry the bare launch SessionId, but history uses `SessionId-N`, so N has to be rebuilt | M | Medium |
| 7 | **P7 typed events and pure reducer** | As in §4.1–4.3, behind the existing signal interface. It also includes: one owner for board objects; an explicit rule for where a board ends, instead of a denylist (B6); and a per-game map from the 10-character reference to the account id (the fix for name collisions) | L | Medium-High (lean on P2's goldens) |
| 8 | **P8 SQLite history** | A **derived index**, rebuilt from `stats.csv` and `matches/*.json`, which stay the source of truth. That removes the risk of losing anyone's history. Promote it to source of truth later, with backups. It must survive truncated JSON and the lossy old boards | M–L | Medium |
| 9 | **P10b release pipeline** | Build on tag in CI; card art from a pinned, checksummed archive (a release asset); one version source (`version.py`, passed to Inno as `/DMyAppVersion`) | M | Medium |
| 9 | **P12 code signing** | SignPath's free OSS program signs CI-built artifacts, so this comes after P10b | S–M | Admin work |
| 10 | **P11 dependency refresh** | Split requirements, drop unused packages, then Python 3.12, PySide6 6.8, PyInstaller 6, pandas 2, Pillow 11. Known traps: PyInstaller 6's `_internal` folder breaks the `_MEIPASS/../assets` and `../cards` lookups unless `contents_directory='.'`; the simulator's `setup.py` imports `distutils`, which 3.12 removed; numpy 1.21 has no 3.12 wheels | M–L | Medium-High (manual DPI check at 100% and 150%) |
| 11 | **P4 fight-replay validation** | Needs an injectable RNG: the simulator calls the global `random` at 49 sites in 22 files. Random buffs and summons show only as `UpdateCard` deltas, and summons get new uids. Comes after P6 and P9 | L | Medium |
| 12 | **P14 overlay consolidation** | After P7. The forwarding is already redundant: `update_comp` reaches the stream overlay twice | M | Medium |
| — | **P13b record-file backfill, full** | Boards and fights from the record files, once the format is decoded | L | High |

**Not recommended:**

- A rewrite in another stack.
- Reading game memory or network traffic. That's fragile, and likely against the game's terms.
- A server-side database of user games beyond the opt-in logs.

## 6. Problems found, not yet fixed

From the second review (B1–B11), checked against the code. File references are as of v4.20.0.

| # | Problem | Evidence | Fixed by |
|---|---|---|---|
| B1 | **The same board objects are shared by three threads.** The log thread runs `from_state` on them for the saved match, the UI thread writes `.level` onto them (`update_comp`), and the sim thread deep-copies them | main_windows.py `LogThread` JOB_BOARDINFO, `update_comp`, `simulate_board`; 4 of 250 saved boards have a non-zero level | P3 / P7 |
| B2 | **Saved boards can't be replayed:** log names instead of ids (0 of 1450 characters have an `SBB_` id), hero level 0 in 246 of 250, tribes empty in 1395 of 1450, `mihri_buff` never written | `from_state` runs without `replace_template_ids` | P3 |
| B3 | **The tests and the release use different simulator copies.** The tracker tests import the installed copy, and `release.sh` tested before installing the submodule | `venv/Lib/site-packages/sbbbattlesim` | P1 (`release.sh` order fixed in this review) |
| B4 | The simulator's `find_packages()` installs its `tests` as a top-level `tests` package, the same name as the tracker's, whose import is what isolates `APPDATA` | `venv/Lib/site-packages/tests` | **Fixed in this review:** `setup.py` excludes `tests` (and uses setuptools, not distutils). A stale gitignored `build/` folder had to be deleted too |
| B5 | A release that crashes at start-up can't update itself: the update check starts at the end of `SBBTracker.__init__` | main_windows.py | P10a |
| B6 | Board gathering ends on a denylist. A new cosmetic event cuts every board short, and nothing checks the result (for example, a Hero on each board) | log_parser.py `COSMETIC_EVENTS` | P7; a runtime check sooner |
| B7 | **Shared games send** every lobby member's full name, 32-hex account id and the ServerIP, and the match json keeps name prefixes. The opt-in text mentions names, not ids or IP | log_sharing.py `game_log`, application.py `SHARE_LOGS_TEXT` | P2's anonymizer. Until then the privacy page states it (done) |
| B8 | `matches/*.json` is written in place, not atomically, and never backed up. Deleting matches leaves their JSON behind | stats.py `save_match_info` | P8 |
| B9 | Every queue that isn't `100P` is recorded as Ranked. The raw queue string isn't kept | log_parser.py `parse` | P3 (store the queue string) |
| B10 | Placement is replaced by "1" whenever final health is above 0, though `Placement:` is now parsed. That would be wrong for a leave with health left, if one is logged | main_windows.py `update_stats` | P3 |
| B11 | Smaller items. Listed below | | |

B11, the smaller items:
- `cost` (CreateCard) and `r` (EnterShopPhase) can be unbound in `process_line`. Every 0.74.16 line has the
  field, so this is latent.
- Player ids are the first 10 characters of the name, so two players sharing those would merge (P7's map fixes it).
- `get_card_path` falls back to a nonexistent `../../assets/Empty.png`, relative to the working directory.
- `replace_template_ids` checks `character.health`, which `Action` doesn't have (it has `cardhealth`).
- A 429 from the log server exits the retry loop and then raises.
- `settings.save` serializes the shared dict while the log thread (`player_id`) or the upload thread
  (`client_id`) can add keys.
- Dead code: `assets/template-ids.json`, `generate_template_ids.py`, the `upload-data` setting, and the hidden
  "SBBTracker Ratings" button. `sbbtracker/resize.py` (an art script that runs on import) belongs in `tools/`.
- `scripts/linux-build.sh` and `release/linux/` are unmaintained. The overlay is Windows-only.
- `bumpversion` isn't installed in the venv, so `release.sh` stops at the bump.
- 261 simulator tests are skipped, mostly multiprocessing ones, deliberately. `test_stats.py` defines
  `test_prized_pig_survival_rate` twice.

## 7. Progress

### Done (4.21.0, 2026-12-08)

Plan steps:
- **P1 CI.** `.github/workflows/tests.yml` runs both suites on Windows for every PR and every push to main. It
  installs the submodule's simulator first.
- **P2 fixture logs.** `sbbtracker/anonymize.py`, plus `tools/make_fixture_log.py`. `tests/fixtures/logs/` holds an
  anonymized 2-game log (25 fights) with a golden summary (`tests/test_fixture_logs.py`), and a test that it holds
  no personal data.
- **P3 fight results and replayable boards.**
  - Every fight's `result` and `damage` are saved.
  - Boards are saved as the simulator's input (`"board-format": 2`).
  - Hero levels come from the fight's own start line.
  - The board objects aren't written to after the parser hands them out (B1, B2).
- **P10a.**
  - A "Get beta updates" setting (Settings, General), which also offers GitHub pre-releases.
  - If the main window can't be built, the tracker offers the latest release instead of dying (B5).
- **P5.** `tools/sim_accuracy.py` and `tools/simcheck/` (check, cmp, stat_cmp) now live in the repo, built on
  `log_parser.replay()` and the fixture logs. The old copies outside the repo are superseded.
- **P9.** `sbbtracker/sim_input.py` builds the simulator's input. The simulator's `from_state` stays for its own
  tests. The schema is documented in `sim_input.py` and the simulator's README.
- **P6 (the coverage part).** `tests/test_card_coverage.py` fails on any in-pool card with neither a simulator
  class nor a reason it needs none. It also checks names shared by several ids, and art when `cards/` is present.

Problems from section 6:
- **B3 and B4.** `release.sh` installs the simulator before testing; the simulator's `setup.py` no longer installs
  a top-level `tests`.
- **B6 (partly).** A board without a hero is logged as an error.
- **B7.** Shared games and "Send logs" are anonymized; the privacy page and opt-in text are updated.
- **B8 (partly).** Match JSON is written atomically.
- **B9.** The matchmaking queue is saved.
- **B10.** The server's `Placement:` is used when it's logged.
- **B11.**
  - `cost` and `r` defaults;
  - a 429 from the log server no longer raises;
  - `settings.save` copies the settings first;
  - the dead `character.health` check, `template-ids.json`, `generate_template_ids.py`, the `upload-data`
    setting and the ratings button are removed;
  - `resize.py` is now `tools/resize_card_art.py`;
  - unused requirements are dropped, and `bumpversion` is installed.

Also: the simulator handles Hermes' Magic Beans; two stale simulator tests are fixed; `log_parser.LogState` holds
the per-game parsing state (the first slice of P7), with `log_parser.replay()` for tests and tools.

### Done on main for 4.22.0 (2026-12-08)

- **P8 SQLite index** (#23). `sbbtracker/history_index.py`, `history.db`, derived from stats.csv and the match
  JSON, rebuilt in the background. Also daily zips of the match JSON, and deleted matches lose their JSON (B8).
- **P13a record-file import** (#26). `sbbtracker/record_import.py` reads the 0.74.16 record files and adds the games
  the tracker missed, automatically at start-up. Game ids are rebuilt per launch, with a heroes-and-placement
  fallback for dedupe. It found that ranked lobbies filled with bots were saved as Practice (fixed in P7).
- **P10b release pipeline** (#22). `.github/workflows/release.yml`: a `v*` tag builds a draft release, and a PEP 440
  pre-release version makes it a GitHub pre-release. Card art comes from the `card-art-1` release asset
  (`scripts/card-art.json`, checksummed). `version.py` is the only version source. Releases go through a version-bump
  PR (`scripts/release.sh`).
- **P14 overlay consolidation** (#24). `sbbtracker/windows/overlay_state.py`: both overlay windows subscribe to one
  model, and no updates are forwarded.
- **P7 reducer and typed events** (#27).
  - `sbbtracker/game.py` holds the per-game bookkeeping that was in `LogThread`, with no Qt or threads.
  - Every log event is a dataclass.
  - Board gathering ends on an allowlist of fight events (B6).
  - `PlayerIds` keeps players with the same 10-character name prefix apart (B11).
  - Practice now means every opponent is a bot.
- **P4 fight-replay validation** (#28, SBBBattleSim#8). There is an RNG seam in the simulator, and
  `tools/fight_replay.py` reports the first step where a replayed fight leaves the log. The card bugs it found are
  fixed in #29 and SBBBattleSim#9: Papa Bear, Court Wizard, four tribes and the start-of-brawl order. The fixture
  went from 6 diverging fights of 25 to 1, and Player-prev from 17 of 62 to 7.
- **P11 dependency refresh** (#30, #32). The versions are now Python 3.12, PySide6 6.8.3, PyInstaller 6.22,
  pandas 2.2, numpy 2.2, Pillow 13 and matplotlib 3.10. The requirements are split into runtime, build and dev files
  with exact pins, and bump-my-version replaces bumpversion.
- **Unit stats** (#31, docs/specs/unit-stats.md Parts 2–4). There is a Units tab, built on the index. Results for
  older matches are inferred from health changes.
- **Repository:**
  - Rulesets on both repos: main changes only through PRs with the tests passing, and only admins create `v*` tags.
  - The simulator has its own CI on 3.10 and 3.12.
  - Dependabot covers actions and pip, with security updates on.

### Still to do

- **Before releasing 4.22.0:**
  - a manual check of the overlay at 100% and 150% scaling and across monitors (Qt 6.8), plus the main window's
    look;
  - live odds in a real game;
  - an upgrade install over 4.21.0.
- **P12** code signing: needs a SignPath application by the maintainer.
- **P13b** full record-file backfill (boards and fights from the record files).
- **Fight divergences** left in Player-prev (see SBBBattleSim#9): Shoulder Faeries, Statue/Medusa, Sporko, Sheep
  slots, Monster Book with Vain-Pire, Pig summons.
- From the review: there is still no `CardCatalog`, so names become ids late. Linux is unmaintained.
