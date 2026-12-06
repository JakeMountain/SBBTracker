# Spec: unit win-rate stats

Status: proposed, not started. Written 2026-12-06.

## Goal

Show, for each unit (character), how your games went when it was on your board. There are two measures, because
they answer different questions:

| Measure | Question | Example |
|---|---|---|
| **Fight win rate** | When this unit is on my board at the start of a fight, how often do I win that fight? | Mim: 53% (draws excluded) over 212 fights |
| **Endgame AVP** | When this unit is on my final board, where do I place on average? | Mim: 4.9 average placement over 31 games |

A unit can rate well on one and badly on the other. For example, it might win early fights and then fall off,
which pulls down its endgame AVP. Showing both side by side is the point.

## What the tracker records today

Each finished game is saved to `%APPDATA%\SBBTracker\matches\<game id>.json`, about 35 KB each:

- `combat-info`: one entry per fight. Each holds `round`, `sim-results` and both boards, keyed by player name.
  Each board has `characters` (`id`, `attack`, `health`, `golden`, `position`, `tribes`), `treasures`,
  `spells`, `hero` and `level`. Your board is under your `player-id`.
- `placement`: your final place.
- `game-mode`: `Ranked`, `Practice`, `SBB99` or `Group`.
- `players`: health per round for every player.

**Missing: the result of each fight.** The game logs it, but the parser drops it:

```
[ActionBrawlComplete] Shonuf8506<x> --> 4 --> Mountain23<U>     winner --> damage --> loser
[ActionBrawlComplete] Mountain23<U> --> 3 --> Todgers039<x>
```

A tie is logged as `Draw:0`. The game's final fight has no `BrawlComplete` line.

## Part 1: record fight results

1. **Parser** (`sbbtracker/parsers/log_parser.py`):
   - `EVENT_BRAWLCOMPLETE` currently goes to `TASK_ENDROUNDGATHER` with no attributes.
   - Give it its own task, which yields `winner`, `loser` and `damage`, or `draw=True`.
   - Player names end in `<U>` (you) or `<x>` (an opponent). Strip these markers.
   - Names can end with a space (`The Field <x>`), so trim them.
2. **Log thread** (`main_windows.py`, the `JOB_ENDGAME` path):
   - Attach the result to the matching `combat-info` entry as `"result": "win" | "loss" | "draw"`, from your
     point of view, plus `"damage": int`.
   - The game's last fight has no `BrawlComplete` line. Fill it in from the game's outcome:
     - placement 1 → `win`;
     - knocked out (health ≤ 0 at the end) → `loss`;
     - otherwise leave `result` unset.
3. **Older matches** (saved before this change): infer each result from `players[*].healths`:
   - your health drops between round N and N+1 → `loss`;
   - the opponent's health drops → `win`;
   - neither drops → `draw`.

   Mark these `"result-source": "inferred"`. Skip a round when the inference is ambiguous, for example when both
   players' health changes or a health value is missing.
4. Also save `"opponent-kind"` on each fight: `"ghost"` when the opponent was already dead (their health was 0
   or less before the fight), otherwise `"player"`. Ghost fights count by default; a later filter can drop them.

The simulator-accuracy tools (`sim_accuracy.py` in `sbb-tracker/tools`, outside the repo) pair fights with results by line number. Once
this lands, they can read `result` instead, which also fixes the mislabelled-last-fight problem noted there.

## Part 2: compute the stats

Add a new module, `sbbtracker/unit_stats.py`, with no Qt imports, so it's testable:

```python
@dataclass
class UnitRow:
    unit: str             # display name, from asset_utils.get_card_name(id)
    fights: int           # fights with the unit on your board, draws included
    wins: int
    losses: int
    draws: int
    fight_win_rate: float # wins / (wins + losses); None if both are 0
    endgame_games: int    # games where the unit was on your final board
    endgame_avp: float    # mean placement over those games
    endgame_top4: float   # share of those games in the top 4
    endgame_wins: int     # first places among those games

def compute(matches: Iterable[dict], *, mode=stats.ALL_MODES, start=None, end=None,
            golden: str = "merge") -> list[UnitRow]: ...
```

**Rules:**
- **Your board only.** Use `combat-info[i][player-id]["characters"]`. Opponent boards could double the sample
  (their result is the opposite of yours), but they mix in other players' skill. That's for later (see Later).
- **Count a unit once per board**, however many copies are on it. Two copies of Mim count as one fight with Mim.
- **Golden copies**, set by `golden`:
  - `"merge"` (the default): golden counts as the same unit;
  - `"split"`: separate rows, e.g. "Mim" and "Mim (golden)";
  - `"golden-only"`: only golden copies.
- **Draws** don't count toward the win rate. Show the draw rate in its own column.
- **Fights with no `result` are skipped**, and so are fights against an empty or unreadable board.
- **Final board**: the last `combat-info` entry, which is the board for your last fight.
- **Filters**: use the same date and mode filters as the stats table (`stats.PlayerStats.select`). Group games
  are left out by default, the same as the other stats. Filter by the game id in `stats.csv` (the json file
  name), so deleted games drop out too.
- **Unknown card ids** (from the revived game's renamed cards): show the raw id rather than dropping the unit.
  `asset_utils.get_card_name` already falls back that way.
- **Minimum sample**: hide rows with fewer than N fights or games. N is a setting, default 20 fights or 5
  games. Without it, the top of the list fills with units seen twice and won twice.

**Performance:** 1,000 games is about 35 MB of JSON.
- Load the matches in a background thread the first time the tab is opened.
- Keep a cache, `unit_stats_cache.json`, with one compact summary per game (units per fight, result, final
  board, placement, mode, date). Key it by file name and mtime, so later opens read only new games.
- Recompute when a game is saved.

## Part 3: show it

Add a new **Units** tab in the main window, next to Hero Stats.

- **Table columns**: Unit (with art, like the hero table), Fights, Fight Win %, Draw %, Endgame Games,
  Endgame AVP, Endgame Top 4 %, Endgame Wins.
- **Sorting**: every column sorts. The default is Fight Win %, descending.
- **Filters**:
  - the same date and mode combos as Hero Stats, sharing their saved settings;
  - a Golden combo (Merge / Split / Golden only);
  - a "Min. sample" spin box;
  - a search box for the unit's name.
- **Hover a row**: show a tooltip with the win rate by stage. Use rounds 1–4, 5–8, 9–12 and 13+, since a unit's
  overall rate depends heavily on when it's usually on the board.
- **Empty state**: before any fight results exist, say that unit stats start with games played on the version
  that ships this. Older games are included only where their results can be inferred.

## Interpreting the numbers (help text in the tab)

Raw rates are biased toward late-game units, because your board is stronger late and you also win more fights
then. So the tab should show, next to Fight Win %, a **"vs. your average"** column: the unit's win rate minus
your overall win rate in the same rounds it appeared in. To compute it, weight your per-round baseline by the
unit's fights in each round. A positive number means you won more often with the unit than you normally do at
that stage.

## Tests (in `tests/`)

- **Parser**: a short log snippet with a win, a loss and a `Draw:0` gives the right results. `<U>` and `<x>`
  are stripped, and a name with a trailing space still matches.
- **Last fight**: filled in from placement (a 1st place is a win; a knockout is a loss).
- **Inference for old matches**: a fixture json with known health changes gives the expected results, and an
  ambiguous round is skipped.
- **`compute()`**: a hand-built set of 3 games checks:
  - fight counts, and draws left out of the rate;
  - two copies on one board counted once;
  - endgame AVP, and all three `golden` options;
  - mode and date filters, with group games left out by default;
  - the minimum sample.
- **Replay test**: run the saved Player.log replay and check that every `combat-info` entry except the last
  has a `result`.

## Later (out of scope here)

- **Treasures and spells**: the same two measures for treasures, and for spells cast in the fight
  (`spells`).
- **Opponent boards**: count their units too, from their side of each fight. This doubles or triples the
  sample, at the cost of mixing in other players' skill. It would be a toggle.
- **Luck-adjusted rate**: compare actual results with `sim-results.win-percent` for the same fights. A unit that
  wins more often than the simulator expects is either underrated by the simulator or a sign that the simulator
  is missing something.
- **Community rates**: aggregate the opted-in shared logs on the server (`server/log-upload`) to show the
  same table across all players. This needs the per-game summaries above to be part of the upload.
- **Synergies**: win rate for pairs of units on the same board. This needs a much larger sample, so it only
  makes sense with community rates.
