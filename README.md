# SBBTracker: Revival Edition <img src="assets/icon.png" width="50" height="50">
A game tracker and in-game overlay for **Storybook Brawl**, updated for the revived game
(client 0.74.x) — ranked, practice (bots) and group games.

This is a community fork of [SBBTracker/SBBTracker](https://github.com/SBBTracker/SBBTracker) by raschy,
which stopped being maintained when the original servers shut down.

## Install
1. Download **[SBBTracker_installer.exe](https://github.com/JakeMountain/SBBTracker/releases/latest/download/SBBTracker_installer.exe)**
   from the [latest release](https://github.com/JakeMountain/SBBTracker/releases/latest).
2. Run it. It installs just for you (no admin prompt) and starts the tracker.
   Windows may warn about an unrecognized app because the installer isn't code-signed:
   click **More info → Run anyway**.
3. Play Storybook Brawl. Leave the tracker running; it follows your games automatically.

Updates install themselves: when a new version is out, the tracker shows a banner — click **Yes**.

Prefer no installer? Download the `-portable.zip` from the release, unzip it anywhere and run
`bin\SBBTracker.exe`. To uninstall, use Windows **Settings → Apps**.

## Features
* **In-game overlay**: hover an opponent's portrait to see the last board you fought,
  and a win / tie / loss simulation of your next fight, with lethal odds (drag the panels anywhere;
  **Ctrl+Alt+H** hides it)
* Hero pick stats (your average placement per hero) right on the hero selection screen
* Last-seen boards for every opponent, with card art
* Live health and XP graphs for the whole lobby
* Match history and stats per hero, with CSV export
* **Luck meter**: how much HP luck saved or cost you in each fight, game and overall, against the simulator's odds
  (a line in the overlay after each fight, a Luck tab, a Luck column in Match History; on by default, turn it off in
  Settings)
* **Fight Replay**: watch any fight again, step by step, like Hearthstone Deck Tracker's replay, with the simulator's
  version of it beside the game's (see below)

<img src="doc/sample-boardcomp.png">
<img src="doc/sample-graph.png">
<img src="doc/sample-stats.png">
<img src="doc/sample-selection.png">

## Troubleshooting
* **Nothing shows up**: start a game in Storybook Brawl. The tracker reads the game's log at
  `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log`.
* **Overlay in the wrong place or not visible**: play in windowed or borderless mode, and see
  Settings → Overlay. The overlay and simulator can be turned off there.
* **The odds stay "-" during a fight**: they show once it is over, so they don't spoil it. To see them as the fight
  starts, turn on Settings → Overlay → *Show odds during combat*.
* **Started the tracker in the middle of a game**: it re-reads the current game automatically.
* Your stats live in `%APPDATA%\SBBTracker`.
* **Games played while the tracker was closed** are added from the game's own record files the next time the
  tracker starts (results only: heroes, placement and MMR, not the boards).
* Anything else: [open an issue](https://github.com/JakeMountain/SBBTracker/issues/new/choose).

## How it works, and what it reads
The tracker reads the game's text log, follows the game's window, and takes a small screenshot of the hero
portraits to work out their order. It doesn't touch the game's memory or network traffic. Sharing your game logs is
opt-in (Settings → Data, [privacy notice](https://sbbtracker-logs.pages.dev/)). For the details, including
exactly what the log contains, see [docs/data-sources.md](docs/data-sources.md).

## Fight Replay
Open it from **Match History** (the **Replay** button in a game's row, or right-click > *Replay fights*), from the
**Board Comps** tab (*Replay*, for the game in progress), or from **Settings > Data > Open a log file...** for any
`Player.log` or `.log.gz`. The tracker keeps each game's fight log from 4.22 on (`matches\<game id>.log.gz`, a few
tens of KB, local only), so fights can be watched after the game has overwritten its logs.

* Step through a fight with the buttons, the timeline, or the keys: **Left/Right** step, **Space** plays, **D** jumps
  to the first step where the simulator did something different, **Up/Down** change fight.
* **Side by side** shows the game's fight and the simulator's; characters that differ are outlined in red and marked
  with a not-equal sign, and a banner says what differs. Fights that matched open in **Real** view.
* **Report** copies a plain-text description of the fight at the current step (both starting boards, both sides'
  events, the divergence, and your note on what looks wrong) with players called Me and Opponent: paste it into a bug
  report. **Save fight for a test** writes the fight's anonymized log lines for a regression test.
* **Share > Save as file...** saves the fight as a `.sbbfight` file for other players. The installer makes
  double-clicking one open it in the tracker; or use **Open...** or drop the file on the window. Nothing in it
  names anyone unless you tick *Show my name*.

## Privacy
SBBTracker runs on your computer and keeps your data there, in `%APPDATA%\SBBTracker`. It connects to the
internet only for:
* **Update checks**: it asks GitHub for the latest release (every 2 hours while running), and downloads the
  installer when you agree to an update. Nothing about you or your games is sent.
* **Sharing game logs, only if you turn it on** (Settings → Data, off by default) or press *Send logs to the
  developer*: the game's log for each finished game and the tracker's match summary, with player names, account ids,
  the server address and your login token removed or replaced before sending. Details:
  [privacy notice](https://sbbtracker-logs.pages.dev/).

It doesn't read the game's memory or network traffic, and it has no ads, analytics or tracking.

## Reporting bugs and sharing logs
Use the [issue forms](https://github.com/JakeMountain/SBBTracker/issues/new/choose). The easiest way to attach logs:
in the tracker, open Settings → Data → **Save logs for a bug report** right after the game in question. It writes `SBBTracker-logs.zip` to
your Desktop with the session ticket removed and player names replaced; attach that zip.

To attach logs by hand instead, two files help most:
* `%APPDATA%\SBBTracker\sbbtracker.log` (the tracker's own log; safe to share). If the tracker was restarted since the
  problem, take `sbbtracker-prev.log` next to it
* `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log` (the game's log; the game
  overwrites it on each launch, so copy it right after the game in question)

**Before sharing `Player.log`, open it in Notepad and delete the line starting with `Session Ticket:`.**
That is a login token for your account. The log also contains player names and a server IP address.

Logs from ordinary games are welcome too, even with no bug: they are used to check the battle simulator's
accuracy (use the "Simulator accuracy / share a game log" form).

## Running from source (Windows, Python 3.12)
The simulator is compiled: install [Rust](https://rustup.rs) first.
```powershell
git clone --recurse-submodules https://github.com/JakeMountain/SBBTracker.git
cd SBBTracker
py -3.12 -m venv venv
.\venv\Scripts\python -m pip install -r requirements-dev.txt
.\venv\Scripts\python -m pip install --no-deps .\sbbtracker\SBBBattleSim\rust\python
.\run.ps1
```
`requirements.txt` is the app's runtime dependencies, `requirements-build.txt` adds what building the installer needs
(PyInstaller) and `requirements-dev.txt` adds the test and release tools; the last one covers everything. (Only
`tools/resize_card_art.py` needs `opencv-python` as well.)

Card art is not in the repo. Run `.\scripts\fetch-card-art.ps1`: it downloads the art the build uses
(pinned in `scripts\card-art.json`, checked against its SHA-256) into `cards\`. (Or copy the `cards` folder from an
installed copy, `%LOCALAPPDATA%\Programs\SBBTracker\cards`.) Without it, boards show
blank cards with the right stats, and the portrait order can't be read off the screen.

The simulator is installed as a normal (non-editable) package, so after changing anything under
`sbbtracker\SBBBattleSim\rust`, reinstall it: `.\venv\Scripts\python -m pip install --no-deps .\sbbtracker\SBBBattleSim\rust\python`.
(Or only build it, which takes seconds: `.\venv\Scripts\python tools\build_engine.py` says what to put on `PYTHONPATH`.)

For testing by hand, `.\scripts\make-dev-shortcut.ps1` puts an **SBBTracker (dev)** shortcut on the desktop that runs
this checkout's code (no console window, no build). It uses your normal tracker data; close an installed tracker
first, since only one runs at a time.

## Tests
```powershell
.\venv\Scripts\python -m unittest discover -s tests -t .            # the tracker
.\venv\Scripts\python -m pytest sbbtracker\SBBBattleSim\tests -q -p no:cacheprovider --rootdir sbbtracker\SBBBattleSim   # the simulator: the game's rules
.\venv\Scripts\python -m pytest sbbtracker\SBBBattleSim\rust\python\tests -q -p no:cacheprovider --rootdir sbbtracker\SBBBattleSim\rust\python   # its Python module
```
or `./scripts/test.sh` in Git Bash, which runs them all. GitHub Actions runs the same on every pull request. The
tracker's tests point `APPDATA` at a temporary folder, so they never touch your real stats.

- **Logs in tests:** `tests/fixtures/logs` holds anonymized game logs, made with `tools/make_fixture_log.py`, with
  their expected parse next to them. One more test replays your own `Player.log` when it exists. Never commit a raw
  log.
- **Simulator checks:**
  - `tools/sim_accuracy.py` scores the simulator's odds against real fights in any logs you give it;
  - `tools/fight_replay.py` replays real fights step by step and shows where the simulator first does something
    else, and which cards were involved;
  - `tests/test_replay_corpus.py` replays every fight in `tests/fixtures/logs/corpus` (anonymized real logs) and
    fails if one that replayed cleanly now diverges; `tools/replay_corpus.py` shows the state and `--update`
    records a new baseline;
  - `tools/simcheck/check.py` and `cmp.py` confirm a change didn't alter any fight it shouldn't have, and say how much
    the odds of the others moved.

## Building a release
Releases are built by GitHub Actions, so anyone with push rights can make one:

1. Run `./scripts/release.sh patch` (or `minor` / `major`) in Git Bash. It tests, bumps the version in
   `sbbtracker/version.py` (the only place it lives) on a branch and opens a PR. Merge it (`main` only takes PRs).
   Then tag the merge commit on `main`: `./scripts/release.sh tag` (or `git tag v<version> <sha>` and
   `git push origin v<version>`). Only repo admins can create `v*` tags.
2. The `Release` workflow tests, builds `SBBTracker_installer.exe` and `SBBTracker-v<version>-portable.zip`, and
   creates a **draft** release for the tag. It fails if the tag isn't `v` + the version in `version.py`.
3. Open the draft on GitHub, write the notes following [docs/release-notes.md](docs/release-notes.md), and publish.

To try a build on volunteers first, mark the release a **pre-release**: only users who turned on Settings →
General → "Get beta updates" are offered it. Publishing a full release updates every user: the in-app updater looks for an asset named exactly
`SBBTracker_installer.exe` on the latest GitHub release, and checks it against the SHA-256 that GitHub publishes.

To build locally (a smoke test), you need the venv above (`requirements-build.txt` is enough), the card art (`.\scripts\fetch-card-art.ps1`) and Inno Setup 6
(`winget install JRSoftware.InnoSetup --scope user`), then `.\scripts\build-windows.ps1`. It writes `dist\SBBTracker_installer.exe` and
`dist\SBBTracker-v<version>-portable.zip`. Run `dist\release\SBBTracker\bin\SBBTracker.exe` to try it; don't use
`dist\SBBTracker\SBBTracker.exe`, which has no `assets` folder beside it. The workflow can also be run by hand
(Actions → Release → Run workflow) to build without releasing.

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits
- **raschy (Andrew Rasch)** wrote the original SBBTracker, and its other contributors built most of what is here.
  The battle simulator is [SBBBattleSim](https://github.com/SBBTracker/SBBBattleSim), maintained here as
  [a fork](https://github.com/JakeMountain/SBBBattleSim).
- **[Hearthstone Deck Tracker](https://github.com/HearthSim/Hearthstone-Deck-Tracker)** (HearthSim) inspired a
  lot of this fork: the first-run walkthrough, lethal odds in the simulator (after Bob's Buddy), hiding the
  overlay with a hotkey, locking the overlay in place, checksum-checked updates and game-mode stats filters. No
  HDT code is used; these are reimplementations of its ideas.

Storybook Brawl and its card art are © Good Luck Games. This project is not affiliated with Good Luck Games.
