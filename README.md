# SBBTracker <img src="assets/icon.png" width="50" height="50">
A game tracker for storybook brawl

Join the SBBTracker Discord: [![SBBTracker discord](https://discordapp.com/api/guilds/909995539888762902/widget.png)](https://discord.gg/2AJctfj239)

## Troubleshooting
See the [FAQ](https://github.com/SBBTracker/SBBTracker/wiki/FAQ) first if you have any issues.
If FAQ doesn't help you, consider creating an issue or posting in the #bugs channel on Discord.

## Features
* Keep track of previous opponent's boards
* Game overlay w/ Simulation
* See history of players' healths
* Record game placements
* Stat analysis of your results
* Export your stats to csv

Get the installer for the latest release [here](https://github.com/SBBTracker/SBBTracker/releases/latest)

<img src="doc/sample-boardcomp.png">
<img src="doc/sample-graph.png">
<img src="doc/sample-stats.png">
<img src="doc/sample-selection.png">

## Running from Source (Windows, Python 3.10)
```powershell
git clone --recurse-submodules https://github.com/JakeMountain/SBBTracker.git
cd SBBTracker
py -3.10 -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
.\venv\Scripts\python -m pip install .\sbbtracker\SBBBattleSim
.\run.ps1
```
Card art is not in the repo. Copy the `cards` folder from an install of the original
[v4.16.1 release](https://github.com/SBBTracker/SBBTracker/releases/tag/v4.16.1) into the repo root
(`C:\Program Files\SBBTracker\cards` by default); without it boards show blank cards with correct stats.

Works with the revived SBB (client 0.74.x), including practice games against bots.

## Contributing
Please see [here](CONTRIBUTING.md)