# Spec: luck meter

Status: approved to build, 2026-12-08. It is on by default for everyone; Settings › General › "Luck meter" turns it off.

## Goal

How much did luck help or hurt you? This is measured per fight, then over a game, a session and your whole history.

**Changed 2026-12-31.** Until then the number shown was what is now called raw luck. Players read it as noise: a fight
they were certain to win could say +0.98 for dealing more damage than usual, and count as much as a win turned into a
loss. What they mean by luck is whether they kept HP they should have lost, or lost HP they should have kept. So the
number shown is now in HP, and raw luck is a second, smaller one.

## The numbers

### Luck: HP saved
```
luck = the damage the simulator expected you to take, on average − the damage you took
```
A win or a draw takes 0. So:
- a fight you couldn't lose has a luck of 0, however hard you hit;
- 90% to win with 10 damage at stake: winning is +1, losing is −9. At 10% to win it is +9 and −1;
- losing by less than usual is good luck, too, even when the loss was certain.

If the simulator is right, it averages 0. Damage dealt isn't in it at all.

Damage isn't capped at the health you had left: the loss that knocks you out is the worst luck there is, and a cap
would make it one of the smallest.

**Fights without margins** (see Raw luck) expect loss% × the average loss. **A loss saved without its damage** counts as
an average loss.

On 80 real games (1,138 fights, 2026-12-31): mean −0.03 HP a fight; standard deviation 2.3 HP a fight and 8 HP a game;
correlation with placement −0.30, against −0.21 for raw luck. The colours follow from this: full red or green at 10 HP
for a fight, 20 HP for a game.

### Raw luck, one fight
On a scale where **0 means the fight went as the simulator's median outcome, +1 is the best outcome it thought possible,
and −1 the worst.**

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

If the simulator is right, raw luck is spread evenly between −1 and +1, whatever the fights were. That makes it the one to
check the simulator with ("Is the simulator fair to you?").

Margins, not just win/draw/loss, so that winning by 12 when 4 was typical counts. To make that possible,
`utils/sim_summary.py` saves the full distribution of margins for each fight (`"margins"`: a margin → count map),
which is small.

**Older fights** (saved before this, with only win/tie/loss percentages) use outcomes only, with loss < draw < win.
The same formula then gives:
- **a win:** loss% + tie%, i.e. how likely you were not to win;
- **a draw:** loss% − win%;
- **a loss:** −(win% + tie%).

Each fight records which basis it used (`luck-basis`: `margin` or `outcome`).

### A game, a session, a lifetime
- **Luck** is the sum over the fights. The lifetime card shows the average per game instead, since a sum over hundreds
  of games drifts far from 0 by chance alone.
- **Damage taken** against what was expected, and **fights won** against the sum of the win chances ("Won 6, expected
  5.2").
- **Upsets:** fights won as the underdog (a loss was likelier than a win) and lost as the favorite.
- **Raw luck** is the average of the fights'.
- **A verdict** in plain words, from how unlikely the luck is if it were pure chance.
  - z = the sum of the fights' luck / √(the sum of their variances). A fight's variance is that of the damage taken
    over the simulator's runs, with the real fight counted as one more run, so an outcome the simulator never saw is
    very unlikely instead of impossible. Fights that could only go one way have none and don't dilute the rest.
  - The readout is "Luckier than **X%** of runs like this", where X = Φ(z), the normal CDF, and "less lucky" when z is
    below 0. The gauge shows the same percentile.
  - The label comes from z:
    - |z| < 1: about even;
    - 1–2: a bit lucky / unlucky;
    - 2–3: lucky / unlucky;
    - more than 3: very lucky / unlucky.

### What's counted
- A fight counts when it has both simulator results and a real result. Results inferred from health changes count,
  and are marked as such.
- Fights where the simulator errored, or was skipped (stale boards), aren't counted.
- Practice and group games are left out by default, as in the other stats, with the same mode and date filters as
  Hero Stats.
- "This session" means games recorded since the tracker started (`stats.session_games`).

## Where it shows (unless the setting is turned off)

1. **Overlay, after each fight:** under the win odds, one line: "Luck **−9.4 HP** · game **−12 HP**". The colour runs
   from red through grey to green. It stays up through the shop phase and is cleared when the next fight's board
   arrives. The streamer overlay shows it too (through `OverlayState`). It is exactly as wide as the odds, in the
   row or the stacked layout; when the text doesn't fit (the narrow stacked column, a long translation) it wraps at
   the "·" onto two lines.
2. **A Luck tab** in the main window, after Units:
   - **Three cards across the top: This game, This session, Lifetime.** Each card has:
     - the luck in HP, big (lifetime: the average per game);
     - a horizontal gauge of the percentile, red on the left, grey in the middle, green on the right;
     - the verdict label and the "Luckier than X% of runs like this" line;
     - damage taken and fights won, each with what was expected; the upsets; raw luck;
     - the number of fights.

     "This game" is the game in progress, or the last game if none is running.
   - **Luck over time:** one bar per game (its HP luck), from red to green, with a rolling 20-game average line. It uses the
     tracker's existing matplotlib setup (`plotting.py`), as the Stats Graphs tab does.
   - **Luckiest wins and unluckiest losses:** the 5 wins and the 5 losses the simulator gave the smallest chance, out of
     those below 50%. Not ranked by HP: the damage at stake grows with the rounds, so that would list late fights
     (Jake, 2026-12-31). Equal chances go by HP. Each table shows date, round, your hero vs theirs,
     the odds luck was measured against, the result, luck and raw luck, and a **▶ Replay** button that opens the fight in
     the Fight Replay (so does double-clicking the row). Every game's log is kept with its match (`game_logs`), so any
     fight, however old, stays replayable; a game played before logs were kept has its button greyed out, saying so.
   - **"Is the simulator fair to you?":** a small histogram of all your fights' raw luck against the flat line a fair
     simulator would give. A lump at one end means either luck or a simulator that's off. Fights of exactly 0 raw luck
     get their own bar in the middle, outside the ten slices and the fair line: they are common (mostly fights the
     simulator was sure of, like a certain draw) and would otherwise swell the slice just above 0.
   - **Filters:** mode and date, shared with Hero Stats.
   - **Help text** (below the cards): what the two numbers mean, and the caveat below.
3. **Match History:** a **Luck** column with each game's HP luck, coloured like the overlay line.

## Data

- **`sim_summary.summarize_simulation`** adds `"margins"`, a {margin: count} map, to the summary saved with each
  fight. That's about 30 entries a fight.
- **`sbbtracker/luck.py`** has no Qt:
  - `fight_luck(sim_results, result, damage) -> FightLuck`: `hp` (the luck shown), `expected_taken`, `hp_var`, `luck` (raw), and more;
  - `aggregate(fights) -> Aggregate`;
  - the label functions.
- **The history index** (`history_index.py`) stores `hp_luck`, `expected_taken`, `hp_var`, `luck` (raw), `luck_basis`
  and `health_luck` (the real margin minus the average one; not shown) on `fights`, computed when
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
- **HP luck:** damage dealt never counts; a flipped result counts by how unlikely it was; it averages 0 when the
  simulator is right; fights without margins or without damage.
- **`aggregate`:** sum, z, percentile, labels, wins and upsets on hand-built inputs, including no fights and fights
  with no variance.
- **Index:** luck stored for both bases; filters; this session.
- **UI** (offscreen):
  - the tab builds and shows an empty state;
  - the cards and tables fill from synthetic data;
  - the overlay line appears after a fight result and clears on the next board;
  - nothing shows with the setting off;
  - a fresh settings file has the setting on.
