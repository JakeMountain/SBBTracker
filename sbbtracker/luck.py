"""
The luck meter (docs/specs/luck.md). No Qt and no pandas: the overlay, the history index and the Luck tab all use it.

How lucky was a fight? The simulator plays it out thousands of times. **Luck is the HP the real fight saved you**:

    hp = the damage the simulator expected you to take, on average - the damage you took

A win or a draw takes 0. So a fight you couldn't lose has no luck however hard you hit, a coin flip that goes wrong costs
what losing it cost, and turning a likely loss into a win is worth the most. If the simulator is right it averages 0.

**Raw luck** is the older, second number: where the fight's *margin* (the damage you dealt for a win, 0 for a draw,
minus the damage you took for a loss) ranks among the simulated ones, so damage dealt counts as much as damage taken:

    luck = P(sim margin < real margin) - P(sim margin > real margin)       -1 ... +1

For a fair simulator it is spread evenly over -1...+1, which makes it the one to check the simulator with.

When the fight showed that the simulator had the boards wrong (a card came out of an opponent's hand, or one it assumed
there didn't), the odds are the ones worked out again after the fight (`known_odds`): what wasn't known before it isn't
luck. A fight saved before the margins were (only win / tie / loss percentages and average damage) is ranked by outcome
alone, loss < draw < win, and its expected damage is the chance of a loss times the average loss.
"""
import math
from dataclasses import dataclass
from typing import Iterable, Optional

BASIS_MARGIN = "margin"
BASIS_OUTCOME = "outcome"
RESULTS = ("win", "loss", "draw")

# HP luck that gets the full red or green. Over 80 real games a fight's was 2.3 HP from 0 on average (standard deviation),
# a game's 8.
FIGHT_FULL_HP = 10
GAME_FULL_HP = 20
# For a fight saved without its margins: how far a loss's damage spreads around its average (the median over the fights
# that have them), and how many runs the odds stand for.
LOSS_SPREAD = 0.16
OUTCOME_RUNS = 1000


@dataclass(frozen=True)
class FightLuck:
    luck: float  # raw luck, -1 ... +1
    basis: str  # BASIS_MARGIN or BASIS_OUTCOME
    health_luck: Optional[float] = None  # the real margin minus the simulator's average margin; None if unknown
    hp: Optional[float] = None  # the luck: expected damage taken minus damage taken; None if unknown
    expected_taken: Optional[float] = None  # the damage the simulator expected you to take
    hp_var: float = 0.0  # how much `hp` varies by chance (a variance), for the verdict on a run of fights
    result: Optional[str] = None  # one of RESULTS
    win: float = 0.0  # the simulator's chances, 0 ... 1
    loss: float = 0.0


@dataclass(frozen=True)
class Aggregate:
    hp: Optional[float]  # the sum of the fights' HP luck; None without fights
    n: int
    z: Optional[float] = None  # `hp` in standard deviations of what chance alone gives in these fights
    percentile: Optional[float] = None  # 0...1: the share of runs like this that you were luckier than (Phi(z))
    label: Optional[str] = None
    raw: Optional[float] = None  # the average raw luck
    expected_taken: float = 0.0  # the damage the simulator expected you to take in all
    wins: int = 0
    expected_wins: float = 0.0
    underdog_wins: int = 0  # won when a loss was likelier
    favorite_losses: int = 0  # lost when a win was likelier

    @property
    def taken(self) -> float:
        return self.expected_taken - (self.hp or 0.0)

    @property
    def score(self) -> Optional[float]:
        """The percentile on -1...+1, for the gauge."""
        return None if self.percentile is None else 2 * self.percentile - 1


def _count_map(margins) -> dict:
    """{margin: count} with integer keys (a map read from JSON has text keys); anything unusable is left out."""
    counts = {}
    if not isinstance(margins, dict):
        return counts
    for key, count in margins.items():
        try:
            margin, count = int(float(key)), float(count)
        except (TypeError, ValueError):
            continue
        if count > 0:
            counts[margin] = counts.get(margin, 0) + count
    return counts


def _fraction(value) -> Optional[float]:
    try:
        return float(value) / 100
    except (TypeError, ValueError):
        return None


def _outcome_odds(sim_results: dict, margins: dict):
    """(win, tie, loss) as shares, from the margin map when there is one, else from the saved percentages."""
    if margins:
        total = sum(margins.values())
        return (sum(c for m, c in margins.items() if m > 0) / total, sum(c for m, c in margins.items() if m == 0) / total,
                sum(c for m, c in margins.items() if m < 0) / total)
    odds = [_fraction(sim_results.get(key)) for key in ("win-percent", "tie-percent", "loss-percent")]
    return tuple(odds) if None not in odds else None


def real_margin(result, damage) -> Optional[int]:
    """The margin of the real fight, from your side; None when it isn't known (a win without its damage)."""
    if result == "draw":
        return 0
    try:
        damage = abs(int(damage))
    except (TypeError, ValueError):
        return None
    if result == "win":
        return damage
    if result == "loss":
        return -damage
    return None


def expected_margin(sim_results: dict, margins: dict) -> Optional[float]:
    """The simulator's average margin: from the map, else from the average win and loss damage and their odds."""
    if margins:
        return sum(m * c for m, c in margins.items()) / sum(margins.values())
    win, loss = _fraction(sim_results.get("win-percent")), _fraction(sim_results.get("loss-percent"))
    try:
        win_damage, loss_damage = float(sim_results.get("win-dmg")), float(sim_results.get("loss-dmg"))
    except (TypeError, ValueError):
        return None
    if win is None or loss is None:
        return None
    return win * win_damage - loss * loss_damage


def known_odds(sim_results: dict) -> dict:
    """The odds of a fight as it really was: worked out again after it with what it showed ("hindsight", saved with the
    fight's own odds: main_windows.end_hindsight) when there are such, else the ones from before it."""
    after = sim_results.get("hindsight")
    if isinstance(after, dict) and _outcome_odds(after, _count_map(after.get("margins"))) is not None:
        return after
    return sim_results


def _taken(sim_results: dict, margins: dict, result, margin: Optional[int]):
    """(hp, expected damage taken, variance) of a fight, from the damage you took in the simulator's runs; all but the
    variance None when it can't be told. A loss saved without its damage counts as an average one."""
    if margins:
        runs = sum(margins.values())
        losses = sum(count for m, count in margins.items() if m < 0)
        expected = sum(-m * count for m, count in margins.items() if m < 0) / runs
        square = sum(m * m * count for m, count in margins.items() if m < 0) / runs
        average_loss = expected * runs / losses if losses else None
    else:
        loss = _fraction(sim_results.get("loss-percent"))
        try:
            average_loss = float(sim_results.get("loss-dmg"))
        except (TypeError, ValueError):
            return None, None, 0.0
        runs, expected = OUTCOME_RUNS, loss * average_loss
        square = expected * average_loss * (1 + LOSS_SPREAD ** 2)
    taken = 0.0 if result != "loss" else -margin if margin is not None else average_loss
    if taken is None:
        return None, None, 0.0
    # The real fight counts as one more run: an outcome the simulator never saw is very unlikely, not impossible (which
    # would make its variance 0 and the verdict infinite).
    mean = (expected * runs + taken) / (runs + 1)
    variance = (square * runs + taken * taken) / (runs + 1) - mean * mean
    return expected - taken, expected, max(0.0, variance)


def fight_luck(sim_results, result, damage) -> Optional[FightLuck]:
    """The luck of one fight, from the simulator's summary saved with it (`sim_summary.summarize_simulation`), the real
    `result` ("win" / "loss" / "draw") and the `damage` it dealt or took. None when it can't be told: the simulator
    errored or never ran, or the fight has no result."""
    if not isinstance(sim_results, dict) or result not in RESULTS:
        return None
    sim_results = known_odds(sim_results)
    margins = _count_map(sim_results.get("margins"))
    margin = real_margin(result, damage)
    odds = _outcome_odds(sim_results, margins)
    if odds is None:
        return None
    win, tie, loss = odds
    hp, expected_taken, hp_var = _taken(sim_results, margins, result, margin)
    rest = dict(hp=hp, expected_taken=expected_taken, hp_var=hp_var, result=result, win=win, loss=loss)
    if margins and margin is not None:
        total = sum(margins.values())
        below = sum(c for m, c in margins.items() if m < margin)
        above = sum(c for m, c in margins.items() if m > margin)
        expected = sum(m * c for m, c in margins.items()) / total
        return FightLuck((below - above) / total, BASIS_MARGIN, margin - expected, **rest)
    luck = {"win": loss + tie, "draw": loss - win, "loss": -(win + tie)}[result]
    expected = expected_margin(sim_results, margins)
    health = margin - expected if margin is not None and expected is not None else None
    return FightLuck(max(-1.0, min(1.0, luck)), BASIS_OUTCOME, health, **rest)


def normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def fight_label(luck: Optional[float]) -> str:
    """"very unlucky" ... "very lucky" for one fight's raw luck."""
    if luck is None:
        return ""
    if luck > 0.6:
        return "very lucky"
    if luck > 0.2:
        return "lucky"
    if luck >= -0.2:
        return "about even"
    if luck >= -0.6:
        return "unlucky"
    return "very unlucky"


def z_label(z: Optional[float]) -> str:
    """The verdict on a run of fights from its z score: about even, (a bit) lucky / unlucky, very lucky / unlucky."""
    if z is None:
        return ""
    size = abs(z)
    if size < 1:
        return "about even"
    word = "lucky" if z > 0 else "unlucky"
    if size < 2:
        return f"a bit {word}"
    if size < 3:
        return word
    return f"very {word}"


def aggregate(fights: Iterable[FightLuck]) -> Aggregate:
    """The HP luck of a run of fights and how remarkable it is: z = the sum over the square root of the fights' summed
    variance. A fight whose HP luck isn't known still counts for the wins and the raw luck."""
    fights = list(fights)
    n = len(fights)
    if not n:
        return Aggregate(None, 0)
    known = [f for f in fights if f.hp is not None]
    hp = sum(f.hp for f in known)
    variance = sum(f.hp_var for f in known)
    z = hp / math.sqrt(variance) if variance > 0 else 0.0  # (no variance: every fight went the only way it could)
    return Aggregate(hp, n, z, normal_cdf(z), z_label(z), raw=sum(f.luck for f in fights) / n,
                     expected_taken=sum(f.expected_taken for f in known),
                     wins=sum(f.result == "win" for f in fights), expected_wins=sum(f.win for f in fights),
                     underdog_wins=sum(f.result == "win" and f.win < f.loss for f in fights),
                     favorite_losses=sum(f.result == "loss" and f.win > f.loss for f in fights))


def percentile_text(aggregate_: Aggregate) -> str:
    """"Luckier than 87% of runs like this" (or "Less lucky than 91% ..." below 0), in English: the tab translates the
    two phrases itself with `percentile_parts`."""
    kind, percent = percentile_parts(aggregate_)
    if kind is None:
        return ""
    if percent > PERCENT_CAP:
        return f"More than {PERCENT_CAP}% of runs like this are {'less lucky' if kind == 'luckier' else 'luckier'}"
    return f"{'Luckier' if kind == 'luckier' else 'Less lucky'} than {percent_str(percent)}% of runs like this"


PERCENT_CAP = 99.9  # a verdict is never 100% (or 0%): nothing is certain


def percent_str(percent: float) -> str:
    """A percent for the verdict: whole numbers, one decimal from 99% (99.4) and below 1% (0.4), and never above
    99.9 or below 0.1 ("more than" / "less than" are the caller's words; this clamps)."""
    percent = max(0.1, min(PERCENT_CAP, percent))
    return f"{percent:.1f}" if percent >= 99 or percent < 1 else f"{round(percent)}"


def percentile_parts(aggregate_: Aggregate):
    """("luckier" or "less", percent 0...100 of runs it beats) of an aggregate; (None, None) without fights."""
    if aggregate_.percentile is None:
        return None, None
    if aggregate_.z >= 0:
        return "luckier", aggregate_.percentile * 100
    return "less", (1 - aggregate_.percentile) * 100


LOW_COLOR, MID_COLOR, HIGH_COLOR = (0xE3, 0x36, 0x5C), (0x9A, 0xA0, 0xA6), (0x4C, 0xC3, 0x7A)  # red, grey, green


def color_for(luck: Optional[float]) -> str:
    """"#rrggbb": red at -1, through grey at 0, to green at +1 (grey for no value)."""
    if luck is None:
        return "#{:02x}{:02x}{:02x}".format(*MID_COLOR)
    luck = max(-1.0, min(1.0, luck))
    end = HIGH_COLOR if luck >= 0 else LOW_COLOR
    share = abs(luck)
    return "#{:02x}{:02x}{:02x}".format(*(round(mid + (edge - mid) * share) for mid, edge in zip(MID_COLOR, end)))


def signed(value: Optional[float], digits: int = 2) -> str:
    """"+0.62" / "-0.30" (with a real minus sign), "-" for no value."""
    if value is None:
        return "-"
    text = f"{value:+.{digits}f}"
    return text.replace("-", "−") if float(text) != 0 else f"{0:.{digits}f}"


def signed_hp(hp: Optional[float]) -> str:
    """"+2.4", "−12": one decimal below 10, whole numbers from there; "-" for no value."""
    return signed(hp, 0 if hp is not None and abs(hp) >= 9.95 else 1)


def color_for_hp(hp: Optional[float], full: float) -> str:
    """`color_for` HP luck: full red or green at `full` HP (FIGHT_FULL_HP for a fight, GAME_FULL_HP for a game)."""
    return color_for(None if hp is None else hp / full)


def histogram(lucks: Iterable[float], bins: int = 10) -> list:
    """How many fights fall in each of `bins` equal slices of -1...+1 (+1 counts in the last)."""
    counts = [0] * bins
    for luck in lucks:
        counts[min(bins - 1, max(0, int((luck + 1) / 2 * bins)))] += 1
    return counts


def histogram_with_even(lucks: Iterable[float], bins: int = 10):
    """(counts, even): `histogram` of the fights whose luck isn't exactly 0, and how many are. Exactly 0 is common and
    says nothing about luck: mostly fights the simulator was sure of (a 100% draw that drew), which a fair simulator
    doesn't spread evenly, so they get a bar of their own instead of swelling the slice just above 0."""
    lucks = list(lucks)
    return histogram((luck for luck in lucks if luck != 0), bins), sum(luck == 0 for luck in lucks)
