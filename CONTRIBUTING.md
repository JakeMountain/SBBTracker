# Contributing

Bug reports and pull requests are welcome at https://github.com/JakeMountain/SBBTracker.

- **Setup and running from source:** see [Running from source](README.md#running-from-source-windows-python-310) in the README.
- **Building the installer:** see [Building a release](README.md#building-a-release).
- **Parser changes:** the tracker reads `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log`.
  Save a copy of a log from a game that shows the problem, and test by replaying it rather than waiting for live games.
- **Bug reports and logs:** use the [issue forms](https://github.com/JakeMountain/SBBTracker/issues/new/choose).
  Attach `%APPDATA%\SBBTracker\sbbtracker.log` and, if relevant, the game's `Player.log`.
  **Delete the `Session Ticket:` line from `Player.log` before sharing it** (it is a login token), and
  remember logs also contain player names and a server IP. Never commit logs to the repo.
- **Pull requests:** keep them small and focused; one fix or feature each. Open an issue first for anything big.
  There are no automated tests for the UI, so say how you tested (replaying a log is ideal).
- **Good places to start:** issues labelled [good first issue](https://github.com/JakeMountain/SBBTracker/labels/good%20first%20issue)
  and [help wanted](https://github.com/JakeMountain/SBBTracker/labels/help%20wanted).
- **Licence:** GPL-3.0; by contributing you agree your changes are released under it.
