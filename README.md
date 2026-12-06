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
  and a win / tie / loss simulation of your next fight (drag the panels anywhere)
* Hero pick stats (your average placement per hero) right on the hero selection screen
* Last-seen boards for every opponent, with card art
* Live health and XP graphs for the whole lobby
* Match history and stats per hero, with CSV export

<img src="doc/sample-boardcomp.png">
<img src="doc/sample-graph.png">
<img src="doc/sample-stats.png">
<img src="doc/sample-selection.png">

## Troubleshooting
* **Nothing shows up**: start a game in Storybook Brawl. The tracker reads the game's log at
  `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log`.
* **Overlay in the wrong place or not visible**: play in windowed or borderless mode, and see
  Settings → Overlay. The overlay and simulator can be turned off there.
* **Started the tracker in the middle of a game**: it re-reads the current game automatically.
* Your stats live in `%APPDATA%\SBBTracker`.
* Anything else: [open an issue](https://github.com/JakeMountain/SBBTracker/issues/new/choose).

## Reporting bugs and sharing logs
Use the [issue forms](https://github.com/JakeMountain/SBBTracker/issues/new/choose). Two files help most:
* `%APPDATA%\SBBTracker\sbbtracker.log` (the tracker's own log; safe to share)
* `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log` (the game's log; the game
  overwrites it on each launch, so copy it right after the game in question)

**Before sharing `Player.log`, open it in Notepad and delete the line starting with `Session Ticket:`.**
That is a login token for your account. The log also contains player names and a server IP address.

Logs from ordinary games are welcome too, even with no bug: they are used to check the battle simulator's
accuracy (use the "Simulator accuracy / share a game log" form).

## Running from source (Windows, Python 3.10)
```powershell
git clone --recurse-submodules https://github.com/JakeMountain/SBBTracker.git
cd SBBTracker
py -3.10 -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
.\venv\Scripts\python -m pip install .\sbbtracker\SBBBattleSim
.\run.ps1
```
Card art is not in the repo. Copy the `cards` folder from an installed copy
(`%LOCALAPPDATA%\Programs\SBBTracker\cards`) into the repo root; without it, boards show
blank cards with correct stats.

## Building a release
Needs the venv above, the `cards` folder, and Inno Setup 6
(`winget install JRSoftware.InnoSetup --scope user`). Then:
```powershell
.\scripts\build-windows.ps1
```
This writes `dist\SBBTracker_installer.exe` and `dist\SBBTracker-v<version>-portable.zip`.
Bump the version in `sbbtracker/version.py`, `.bumpversion.cfg` and `scripts/sbbt.iss` first. The in-app updater looks for an
asset named exactly `SBBTracker_installer.exe` on the latest GitHub release.

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits
- **raschy (Andrew Rasch)** wrote the original SBBTracker, and its other contributors built most of what is here.
  The battle simulator is [SBBBattleSim](https://github.com/SBBTracker/SBBBattleSim).
- **[Hearthstone Deck Tracker](https://github.com/HearthSim/Hearthstone-Deck-Tracker)** (HearthSim) inspired a
  lot of this fork: the first-run walkthrough, lethal odds in the simulator (after Bob's Buddy), hiding the
  overlay with a hotkey, locking the overlay in place, checksum-checked updates and game-mode stats filters. No
  HDT code is used; these are reimplementations of its ideas.

Storybook Brawl and its card art are © Good Luck Games. This project is not affiliated with Good Luck Games.
