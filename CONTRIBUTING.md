# Contributing

Bug reports and pull requests are welcome at https://github.com/JakeMountain/SBBTracker.

- **Setup and running from source:** see [Running from source](README.md#running-from-source-windows-python-310) in the README.
- **Building the installer:** see [Building a release](README.md#building-a-release).
- **What the tracker reads:** [docs/data-sources.md](docs/data-sources.md) documents what the game's log
  contains and what it leaves out, what is read off the screen, and what data and art the repo provides itself.
  Update it when you change any of that.
- **Parser changes:** the tracker reads `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log`.
  Save a copy of a log from a game that shows the problem, and test by replaying it rather than waiting for live games.
- **Logs in tests:** to add a game to `tests/fixtures/logs`, run `tools/make_fixture_log.py`, which strips and
  anonymizes it. Read the result before committing it.
- **Simulator changes:** check them with `tools/simcheck` (see the README's Tests section). If one changes the
  odds, say so in the PR, with `tools/sim_accuracy.py`'s Brier score before and after if you have logs. Simulator
  changes go to [the simulator fork](https://github.com/JakeMountain/SBBBattleSim) first (open the PR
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
- **Bug reports and logs:** use the [issue forms](https://github.com/JakeMountain/SBBTracker/issues/new/choose).
  Attach `%APPDATA%\SBBTracker\sbbtracker.log` and, if relevant, the game's `Player.log`.
  **Delete the `Session Ticket:` line from `Player.log` before sharing it** (it is a login token), and
  remember logs also contain player names and a server IP. Never commit logs to the repo.
- **Pull requests:** keep them small and focused; one fix or feature each. Open an issue first for anything big.
  Run the tests ([README](README.md#tests), or `./scripts/test.sh`) and add one for what you fixed. The UI tests
  run Qt offscreen, so they can check sizes and state, but not how things look. Say how you tested (replaying a
  log is ideal), and attach a screenshot for a UI change.
- **Good places to start:** issues labelled [good first issue](https://github.com/JakeMountain/SBBTracker/labels/good%20first%20issue)
  and [help wanted](https://github.com/JakeMountain/SBBTracker/labels/help%20wanted).
- **Licence:** GPL-3.0; by contributing you agree your changes are released under it.
