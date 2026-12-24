# Spec: luck meter

Status: approved to build, 2026-12-08. It is on by default for everyone; Settings › General › "Luck meter" turns it off.

## Goal

How lucky were you? This is measured per fight, then over a game, a session and your whole history. It is on a
scale where **0 means the fight went exactly as the simulator expected on average (its median outcome), +1 is the
best outcome the simulator thought possible, and −1 the worst.**

## The number

### One fight
Before each fight, the simulator plays it out thousands of times. Each run ends with a **margin** from your side:

- **win:** the damage you dealt, as a positive number;
- **draw:** 0;
- **loss:** the damage you took, as a negative number.

The real fight's margin is then ranked among the simulated ones:

```
luck = P(sim margin < real margin) − P(sim margin > real margin)
```

That is the mid-rank percentile rescaled to −1…+1:
- **0:** the real margin was the simulator's median.
- **+1:** every simulated run did worse than what really happened.
- **−1:** every simulated run did better.

**What the fight showed isn't luck.** The odds before a fight can be wrong about an opponent's hand (a card nobody had
seen, or one assumed from an earlier fight that is gone), a Captain Croc's contents or an "everywhere" bonus. When the
fight shows it, the odds are worked out again (the `hindsight` saved with the fight's odds), and luck is measured
against those (`luck.known_odds`; decided 2026-12-23). The odds shown during the fight stay as they were.

If the simulator is right, luck averages 0 over many fights, so a long-run average away from 0 really is luck (or the
simulator being wrong; see Caveats).

Margins, not just win/draw/loss, so that winning by 12 when 4 was typical counts as lucky. To make that possible,
`utils/sim_summary.py` saves the full distribution of margins for each fight (`"margins"`: a margin → count map),
which is small.

**Older fights** (saved before this, with only win/tie/loss percentages) use outcomes only, with loss < draw < win.
The same formula then gives:
- **a win:** loss% + tie%, i.e. how likely you were not to win;
- **a draw:** loss% − win%;
- **a loss:** −(win% + tie%).

Each fight records which basis it used (`luck-basis`: `margin` or `outcome`).

**Health luck** is a second, concrete readout: the real margin minus the simulator's average margin, in health. For
example, "+6" means the fight went 6 health better than expected.

### A game, a session, a lifetime
- **Luck** is the average of the fights' luck, so it stays on the same −1…+1 scale.
- **Health luck** is the sum over the fights: "+14 health vs expected this game".
- **A verdict.** An average near 0 over many fights is more remarkable than one big swing, so aggregates also get one
  in plain words, from how unlikely the average is if it were pure chance.
  - A fair fight's luck spreads evenly between −1 and +1, with a standard deviation of 1/√3. So over n fights:
    z = mean · √(3n).
  - The readout is "Luckier than **X%** of runs like this", where X = Φ(z), the normal CDF, and "less lucky" when z is
    below 0.
  - The label comes from z:
    - |z| < 1: about even;
    - 1–2: a bit lucky / unlucky;
    - 2–3: lucky / unlucky;
    - more than 3: very lucky / unlucky.
- **A single fight** gets labels from its own value:
  - below −0.6: very unlucky;
  - below −0.2: unlucky;
  - −0.2 to 0.2: about even;
  - above 0.2: lucky;
  - above 0.6: very lucky.

### What's counted
- A fight counts when it has both simulator results and a real result. Results inferred from health changes count,
  and are marked as such.
- Fights where the simulator errored, or was skipped (stale boards), aren't counted.
- Practice and group games are left out by default, as in the other stats, with the same mode and date filters as
  Hero Stats.
- "This session" means games recorded since the tracker started (`stats.session_games`).

## Where it shows (unless the setting is turned off)

1. **Overlay, after each fight:** under the win odds, one line: "Luck **+0.62** · game **+0.18**". The colour runs
   from red through grey to green. It stays up through the shop phase and is cleared when the next fight's board
   arrives. The streamer overlay shows it too (through `OverlayState`). It is exactly as wide as the odds, in the
   row or the stacked layout; when the text doesn't fit (the narrow stacked column, a long translation) it wraps at
   the "·" onto two lines.
2. **A Luck tab** in the main window, after Units:
   - **Three cards across the top: This game, This session, Lifetime.** Each card has:
     - the luck number, big;
     - a horizontal −1…+1 gauge with a marker, red on the left, grey in the middle, green on the right;
     - the verdict label and the "Luckier than X% of runs like this" line;
     - health luck, e.g. "+14 health vs expected";
     - the number of fights.

     "This game" is the game in progress, or the last game if none is running.
   - **Luck over time:** one bar per game, from red to green, with a rolling 20-game average line. It uses the
     tracker's existing matplotlib setup (`plotting.py`), as the Stats Graphs tab does.
   - **Luckiest and unluckiest fights:** two short tables of 5 fights each, showing date, round, your hero vs theirs,
     the odds luck was measured against, the result, luck and health luck, and a **▶ Replay** button that opens the fight in
     the Fight Replay (so does double-clicking the row). Every game's log is kept with its match (`game_logs`), so any
     fight, however old, stays replayable; a game played before logs were kept has its button greyed out, saying so.
   - **"Is the simulator fair to you?":** a small histogram of all your fights' luck against the flat line a fair
     simulator would give. A lump at one end means either luck or a simulator that's off. Fights of exactly 0 luck
     get their own bar in the middle, outside the ten slices and the fair line: they are common (mostly fights the
     simulator was sure of, like a certain draw) and would otherwise swell the slice just above 0.
   - **Filters:** mode and date, shared with Hero Stats.
   - **Help text** (below the cards): what 0, +1 and −1 mean, and the caveat below.
3. **Match History:** a **Luck** column per game, coloured like the overlay line.

## Data

- **`sim_summary.summarize_simulation`** adds `"margins"`, a {margin: count} map, to the summary saved with each
  fight. That's about 30 entries a fight.
- **`sbbtracker/luck.py`** has no Qt:
  - `fight_luck(sim_results, result, damage) -> FightLuck(luck, basis, health_luck)`;
  - `aggregate(fights) -> Aggregate(mean, n, z, percentile, label, health_luck)`;
  - the label functions.
- **The history index** (`history_index.py`) stores `luck`, `luck_basis` and `health_luck` on `fights`, computed when
  a match is indexed, so old matches get the outcome basis. This bumps the schema version.
- **The live overlay line** is computed in the main window when a fight's result and its simulator results are both
  known. The two can arrive in either order. When the odds are worked out again after the fight, so are its luck and
  the game's; if the game was already saved by then (its last fight), it is saved again.

## Caveats (help text)

- Luck is measured against the simulator. When the simulator gets a card wrong, that shows up as luck: good luck if
  it underrates the card, bad luck if it overrates it. A lifetime number far from 0 is worth a look in the Fight
  Replay.
- What the simulator never gets to see (a hand the fight didn't show, a secret) also counts as luck. Fights played
  before 2026-12-23 where a card assumed in an opponent's hand never came out were not worked out again, so their luck
  still includes that guess.

## Tests

- **`fight_luck`:**
  - median → 0, best → +1 and worst → −1;
  - ties split evenly;
  - the outcome basis matches the formulas above;
  - a missing margin map falls back to the outcome basis.
- **`aggregate`:** mean, z, percentile and labels on hand-built inputs, including n = 1 and n = 0.
- **Index:** luck stored for both bases; filters; this session.
- **UI** (offscreen):
  - the tab builds and shows an empty state;
  - the cards and tables fill from synthetic data;
  - the overlay line appears after a fight result and clears on the next board;
  - nothing shows with the setting off;
  - a fresh settings file has the setting on.
