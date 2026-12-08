# Spec: unit win-rate stats

Status: Parts 1-4 built (Part 1 item 1-2 in 4.21.0 along with boards saved in the simulator's format,
`"board-format": 2`; the rest in the change that adds the Units tab). Written 2026-12-06.

**How it differs from what is written below** (the spec was written before the history index existed):

- **No `unit_stats_cache.json`.** The numbers are computed from the SQLite index (`sbbtracker/history_index.py`,
  `history.db`), which is derived from `stats.csv` and `matches/*.json` and rebuilt at start-up. Its schema version is
  2: `fights.result_source` / `opponent_kind` are filled for old matches too, and a `finals` table holds every
  final board with its place. `unit_stats.compute()` and `conditional()` take the index, not raw matches.
- **Inferred results (Part 1 item 3) live in the index, not in the JSON.** A match with no `result` at all gets them
  worked out when it is indexed (`sbbtracker/fight_results.py`), stored with `result_source = 'inferred'`. The match
  files are never rewritten. The Units tab says how many results were recorded and how many inferred. Rules: your
  health drops: loss; theirs drops: win; neither: draw; both, or a missing number: skipped. Two additions: a ghost's
  health can't drop, so a fight against a ghost with no health lost by you counts as a win (a draw looks the same, and
  skipping those would keep only the losses); the last fight has no later health number, so your placement says it
  (1st: win, otherwise a loss).
- **`opponent-kind` (item 4)** is saved on each fight when a game ends (`game.record_opponent_kinds`) and worked out
  from the health history for older matches. Ghost fights count (there is no filter for them yet).
- **Health alignment** (measured on 125 fights of 9 matches, and checked against the 25 fights of the fixture logs, where
  the inferred and logged results agree on every one): the health lost in round R's fight shows at `healths[R + 1]`.
- **The minimum sample** is one spin box (fights; a unit also qualifies with a quarter of that many endgame games).
  Partner view: its own minimum (games with both units).
- **Part 4 places** come from `fight_results.final_places`: your placement is fixed, everyone else is ordered by the
  round they were knocked out, ties and the players still alive in the last record share the average of the places they
  fill. An opponent's final board is the last one you saw up to their knockout round (or the game's end), if that was at
  most 2 rounds before it.
- `conditional()` returns the rows; `anchor_summary()` gives the header's game count and AVP.

## Goal

Show, for each unit (character), how your games went when it was on your board. There are two measures, because
they answer different questions. Part 4 adds a third: which units go best *with* a given tier 6 unit.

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

A tie is logged as `Draw:0`. Every fight has one, including the game's final fight. (This spec first said the
final fight had none; a check of 6 games and 78 fights in December 2026 found one per fight.) `BrawlComplete` can
also arrive while the boards are still being gathered, so the new task has to end board gathering as well as
record the result.

## Part 1: record fight results

1. **Parser** (`sbbtracker/parsers/log_parser.py`):
   - `EVENT_BRAWLCOMPLETE` currently goes to `TASK_ENDROUNDGATHER` with no attributes.
   - Give it its own task, which yields `winner`, `loser` and `damage`, or `draw=True`.
   - Player names end in `<U>` (you) or `<x>` (an opponent). Strip these markers.
   - Names can end with a space (`The Field <x>`), so trim them.
2. **Log thread** (`main_windows.py`, the `JOB_ENDGAME` path):
   - Attach the result to the matching `combat-info` entry as `"result": "win" | "loss" | "draw"`, from your
     point of view, plus `"damage": int`.
   - As a guard, if a fight still has no result when the game ends (a disconnect, a log cut short), fill it in
     from the game's outcome:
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
- **Draws** don't count toward the win rate, but the draw rate gets its own column. It's worth seeing: a unit
  with a high draw rate (shields, big healthy blockers) is often in stalemate boards, and draws cost nobody
  health.
- **Fights with no `result` are skipped**, and so are fights against an empty or unreadable board.
- **Final board**: the last `combat-info` entry, which is the board for your last fight.
- **Filters**: use the same date and mode filters as the stats table (`stats.PlayerStats.select`). Practice and
  group games are left out by default, the same as the other stats. Filter by the game id in `stats.csv` (the json file
  name), so deleted games drop out too.
- **Unknown card ids** (from the revived game's renamed cards): show the raw id rather than dropping the unit.
  `asset_utils.get_card_name` already falls back that way.
- **Minimum sample**: hide rows with fewer than N fights or games. N is a setting, default 20 fights or 5
  games. Without it, the top of the list fills with units seen twice and won twice.

**Performance:** 1,000 games is about 35 MB of JSON.
- Load the matches in a background thread the first time the tab is opened.
- ~~Keep a cache, `unit_stats_cache.json`~~: the history index does this job (see the top). Measured on a made-up
  1,000-game history: index rebuild 2.6 s (once, at start-up, in the background), `compute()` 0.2 s,
  `conditional()` 0.2 s.
- Recompute when a game is saved (the tab marks itself stale and reloads when it is shown).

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

Opponents have the same units available at the same stage, so across a whole lobby every round's fights are won
50% of the time, and a unit's raw rate isn't skewed just by being a late-game unit. Your *own* win rate does
vary by round, though. Some players win early and fade, and others give up early fights to build a late board.
So the tab also shows a secondary **"vs. your average"** column: the unit's win rate minus your win rate in the
rounds it appeared in, weighting your per-round rate by the unit's fights in each round. If your win rate is
about the same in every round, this column is just the raw rate minus your overall rate. The raw rate stays the
main, default-sorted column.

## Part 4: conditional AVP ("what goes best with Pumpkin King?")

**Question:** given a key unit on your final board, which other units on that board go with a better
average placement? For example: with Pumpkin King on your final board, which partner lowers AVP the most?

**Scope:** the key unit (the *anchor*) is a tier 6 unit. Take the tier from the card data (`Level`, via
`asset_utils`); the saved boards' `cost` field matches it. Partners can be any unit. A "Partners: tier 6 only"
toggle helps while data is thin.

**Measure**, for anchor K and partner U, over final boards that have K:

| Column | Meaning |
|---|---|
| With U | games with K and U on the final board, and their AVP |
| Without U | games with K but not U, and their AVP |
| Change | AVP without U minus AVP with U, in places. Positive means better with U. |
| Adjusted change | the same, after shrinkage (below). This is the default sort. |

- **Shrinkage:** few games have any one pair, and a pair seen 3 times with three 1st places would top the
  list. Pull the "with U" AVP toward the anchor's overall AVP: `(n·AVP_with + m·AVP_K) / (n + m)`, with a prior
  weight of m = 10 games. Then rank by the adjusted change.
- **Uncertainty:** also show a rough 90% range. A placement's spread is about 2.3 places, so the range is
  ±1.645·2.3·√(1/n_with + 1/n_without). Grey out rows whose range crosses 0.
- **Minimum sample:** 5 games with both units (a setting).
- **Count once per board** and merge golden copies, as in Part 2.

**Where the data comes from.** One final board per game is thin: 300 games might have Pumpkin King on 25
final boards. Two ways to get more, in order:

1. **Opponents' boards, from your own games.** Every saved game has the boards of the opponents you fought,
   and `players[*].healths` gives every player's elimination round. That gives each opponent's place:
   - the order they were knocked out;
   - players knocked out in the same round share the average of their places.

   Use an opponent's last board seen within 2 rounds of their elimination (or of the game's end, for whoever
   outlasted you) as their final board. Skip players with no board seen that late. This gives up to 8 boards
   per game instead of 1. It's a toggle, on by default for this view only. Your own board stays the only
   source for Parts 2 and 3.
2. **Community data.** The shared logs (`server/log-upload`) hold the same match data from every opted-in
   player. A server-side job can compute this table across everyone and publish it, and the tab can offer
   "Mine / Everyone". This is where the question really gets answered. It needs the per-game summary (final
   boards and places for all players) added to the upload.

**Caveat (help text):** this shows *association*, not cause. Units that share a tribe or a build show up
together, so a partner can look good because it marks a strong build rather than because it helps the anchor.
Comparing against "the anchor without U", rather than all boards, already removes some of this.

**UI:** in the Units tab, add a **"With"** combo listing tier 6 units, default "(none)". Choosing one switches
the table to the partner view above. The header names the anchor and its overall AVP, e.g. "Final boards with
Pumpkin King: 25 games, AVP 3.8".

**API:**

```python
@dataclass
class PartnerRow:
    unit: str
    games_with: int
    avp_with: float
    games_without: int
    avp_without: float
    change: float           # avp_without - avp_with; positive is better
    adjusted_change: float  # after shrinkage
    margin: float           # half-width of the 90% range

def conditional(matches, anchor: str, *, include_opponents=True, partners_tier6_only=False,
                min_games=5, prior_games=10, mode=stats.ALL_MODES, start=None, end=None) -> list[PartnerRow]: ...
```

## Tests (in `tests/`)

- **Parser**: a short log snippet with a win, a loss and a `Draw:0` gives the right results. `<U>` and `<x>`
  are stripped, and a name with a trailing space still matches.
- **Last fight**: filled in from placement (a 1st place is a win; a knockout is a loss).
- **Inference for old matches**: a fixture json with known health changes gives the expected results, and an
  ambiguous round is skipped.
- **`conditional()`**: a hand-built set of games with a known answer checks the with/without split, the
  shrinkage, the minimum sample, that the anchor is never listed as its own partner, and that tied
  eliminations get the average of the tied places.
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
- **Other anchors**: treasures as the anchor ("best units with Bad Moon"), or any tier, once there's enough
  community data.
- **Fight win rate for pairs**: the Part 4 view for fight win rate instead of AVP.
