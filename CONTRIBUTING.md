# Contributing

Bug reports and pull requests are welcome at https://github.com/JakeMountain/SBBTracker.

- **Setup and running from source:** see [Running from source](README.md#running-from-source-windows-python-312) in the README.
- **Building the installer:** see [Building a release](README.md#building-a-release).
- **Repository rules:** `main` can't be pushed to directly: changes go through a pull request whose `tests` check
  passes, and `main` can't be force-pushed or deleted. Only repo admins can create `v*` tags. Merge with a merge
  commit or squash (no rebase); head branches are deleted on merge. Simulator (submodule) PRs must be merged with a
  merge commit, so the commits this repo pins stay reachable.
- **Releasing:** a PR bumps `sbbtracker/version.py` (`./scripts/release.sh patch`), then an admin tags the merge
  commit on `main` (`./scripts/release.sh tag`); CI builds the installer and portable zip and
  creates a **draft** GitHub release. The maintainer writes the notes ([docs/release-notes.md](docs/release-notes.md)) and
  publishes it; nothing reaches users until then. Details in the README.
- **Branching:** trunk-based. Pull requests go to `main`, and releases are tags on `main`; there are no long-lived
  release branches. Only when an old release needs a fix while `main` has moved on: branch `release/X.Y` from tag
  `vX.Y.Z`, fix there (cherry-pick from `main` where possible), bump to X.Y.Z+1 (through a PR into that branch), and tag it there. The tag
  workflow builds it the same way (it doesn't care which branch the tag is on).
- **Pre-releases:** a version with a PEP 440 pre-release suffix in `sbbtracker/version.py` (`4.22.0b1`, `4.22.0rc1`; tag
  `v4.22.0b1`) makes the draft a GitHub **pre-release**, so only users with "Get beta updates" on are offered it.
- **Card art:** the game's card images aren't in git. The build downloads a pinned zip from the `card-art-N`
  GitHub release (`scripts/card-art.json` holds its URL and SHA-256; `scripts/fetch-card-art.ps1` fetches and verifies
  it). That release is a build input, never an app release: it is a pre-release and not marked latest, and the updater
  ignores releases without `SBBTracker_installer.exe`. When the game's art changes, with the new images in `cards\`:
  ```powershell
  tar -a -c -f cards-2.zip -C cards .    # PNGs at the zip's top level, no cards\ folder inside
  (Get-FileHash cards-2.zip).Hash.ToLower()
  gh release create card-art-2 cards-2.zip --prerelease --latest=false --target main --title "Card art 2 (build input, not an app release)" --notes "..."
  ```
  then put the new URL and hash in `scripts/card-art.json` and open a PR (it triggers a test build). Keep older
  `card-art-N` releases so old tags still build.
- **What the tracker reads:** [docs/data-sources.md](docs/data-sources.md) documents what the game's log
  contains and what it leaves out, what is read off the screen, and what data and art the repo provides itself.
  Update it when you change any of that.
- **Parser changes:** the tracker reads `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log`.
  Save a copy of a log from a game that shows the problem, and test by replaying it rather than waiting for live games.
- **Logs in tests:** to add a game to `tests/fixtures/logs`, run `tools/make_fixture_log.py`, which strips and
  anonymizes it. Read the result before committing it.
- **Fixing the simulator:** read [docs/fixing-the-simulator.md](docs/fixing-the-simulator.md) first. A wrong fight
  means some mechanic is modelled wrongly: find and fix the mechanic, sweep the other cards that share it, and test
  the rule rather than the one board that showed it.
- **Simulator changes:** check them with `tools/simcheck` (see the README's Tests section). If one changes the
  odds, say so in the PR, with `tools/sim_accuracy.py`'s Brier score before and after if you have logs. Simulator
  changes are made in its Rust engine (`sbbtracker/SBBBattleSim/rust`, see its README for how to add a card) and go to
  [the simulator fork](https://github.com/JakeMountain/SBBBattleSim) first (open the PR
  with `--repo JakeMountain/SBBBattleSim`, or `gh` targets the archived original), then bump the submodule here.
- **Finding simulator bugs:** `tools/fight_replay.py` replays every fight in a log through the simulator, steering
  its random choices (who attacks first on a tie, attack targets, random targets, summons and spells) to what the log
  shows, and reports where each fight first goes differently:

  ```powershell
  .\venv\Scripts\python tools\fight_replay.py "$env:USERPROFILE\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player-prev.log" --json out.json
  .\venv\Scripts\python tools\fight_replay.py <log> --fight 9     # one fight in full
  ```

  A fight is cut into steps: step 0 is everything before the first attack, step N the Nth attack and what follows
  it. For each step it compares who attacked whom, the characters summoned (or transformed), the ones that died,
  and every character's attack and health at the end of the step; then the winner and damage. It lists each fight
  as clean or diverged (step, what differs, the cards involved, and the cards the log shows acting on them then), and
  a table of the cards most often at a first divergence. Start with the most common: replay one of its fights with
  `--fight`, read the log around the line it gives, fix the card in the simulator and replay again. Damage that
  differs only in how it's dealt (a stat change instead of damage) is noted, not counted, and "left to chance" counts
  the random choices it couldn't match to the log. What's compared is described in `sbbtracker/fight_replay.py`,
  and the log events it reads in [docs/data-sources.md](docs/data-sources.md#the-fight-play-by-play).
- **The replay corpus:** `tests/fixtures/logs/corpus` holds anonymized logs (93 real fights) with `baseline.json`,
  what each fight did when it was last checked. `tests/test_replay_corpus.py` replays them all in a few seconds and
  fails when a fight that replayed cleanly now diverges (or is skipped), or diverges at an earlier step; the failure
  names the fight, step, what differs and the cards. Fights that got better pass, with a note. After a change you
  have checked, `tools/replay_corpus.py --update` writes the new baseline (without `--update` it shows the
  comparison; extra log paths are replayed too, not compared). When a log shows a bug, add its fixture to the
  corpus: `tools/make_fixture_log.py <log> tests/fixtures/logs/corpus/<name>.log.gz --games 99`, read the result
  (nothing in it may identify anyone), then `--update`.
- **Combat order:** [docs/combat-trigger-order.md](docs/combat-trigger-order.md) says in what order a fight's
  triggers happen, with the log evidence for each rule. Read it before touching combat code, and when a fix changes
  an order, change its rule there first. `tools/trigger_order.py` checks the rules against logs (and `--discover`
  finds new ones); the fixture is checked in CI.
- **Watching a fight, and turning it into a test:** the Fight Replay window (Match History > *Replay*, or *Open a
  log file...* in Settings > Data) shows the same comparison as `tools/fight_replay.py` on boards that look like the
  game's, step by step. A report pasted by someone (the window's *Report*) holds both starting boards, the step, both
  sides' events and the divergence, with players called Me and Opponent: read the step and the cards named, fix the
  card in the simulator, then reproduce it with the fight itself. A saved fight, either *Save fight for a test* (a
  `.log.gz`) or a shared `.sbbfight` (Share > Save as file; its `log` field is the same anonymized text, gzipped
  JSON), becomes a test the same way: put the log in `tests/fixtures/logs`, read it with
  `fight_replay.read_fights`, and assert on `replay_fight(...)` (see `tests/test_fight_replay.py`). Open a
  `.sbbfight` and press *Re-run with my simulator* to check a fix against it. The engine is
  `sbbtracker/fight_replay.py` (`detail_replay`), the files `sbbtracker/fight_share.py` and
  `sbbtracker/fight_file.py`, the window `sbbtracker/windows/fight_replay_window.py`.
- **Bug reports and logs:** use the [issue forms](https://github.com/JakeMountain/SBBTracker/issues/new/choose).
  Attach the zip from Settings → Data → **Save logs for a bug report** (session ticket removed, player names replaced). By hand:
  `%APPDATA%\SBBTracker\sbbtracker.log` and, if relevant, the game's `Player.log`.
  **Delete the `Session Ticket:` line from `Player.log` before sharing it** (it is a login token), and
  remember logs also contain player names and a server IP. Never commit logs to the repo.
- **Pull requests:** keep them small and focused; one fix or feature each. Open an issue first for anything big.
  Run the tests ([README](README.md#tests), or `./scripts/test.sh`) and add one for what you fixed. The UI tests
  run Qt offscreen, so they can check sizes and state, but not how things look. Say how you tested (replaying a
  log is ideal), and attach a screenshot for a UI change.
- **Good places to start:** issues labelled [good first issue](https://github.com/JakeMountain/SBBTracker/labels/good%20first%20issue)
  and [help wanted](https://github.com/JakeMountain/SBBTracker/labels/help%20wanted).
- **Licence:** GPL-3.0; by contributing you agree your changes are released under it.
