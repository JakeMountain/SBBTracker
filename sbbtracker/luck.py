"""
The luck meter (docs/specs/luck.md). No Qt and no pandas: the overlay, the history index and the Luck tab all use it.

How lucky was a fight? The simulator plays it out thousands of times, each run ending with a *margin* from your side
(the damage you dealt for a win, 0 for a draw, minus the damage you took for a loss). The real fight's margin is ranked
among those:

    luck = P(sim margin < real margin) - P(sim margin > real margin)       -1 ... +1

0 is the simulator's median outcome, +1 the best it thought possible, -1 the worst. When the fight showed that the
simulator had the boards wrong (a card came out of an opponent's hand, or one it assumed there didn't), the odds are
the ones worked out again after the fight (`known_odds`): what wasn't known before it isn't luck. A fight saved before the margins
were (only win / tie / loss percentages) is ranked by outcome alone: loss < draw < win.
"""
import math
from dataclasses import dataclass
from typing import Iterable, Optional

BASIS_MARGIN = "margin"
BASIS_OUTCOME = "outcome"
RESULTS = ("win", "loss", "draw")

# The luck of a fair fight is spread evenly over -1...+1: standard deviation 1/sqrt(3).
LUCK_SD = 1 / math.sqrt(3)


@dataclass(frozen=True)
class FightLuck:
    luck: float  # -1 ... +1
    basis: str  # BASIS_MARGIN or BASIS_OUTCOME
    health_luck: Optional[float] = None  # the real margin minus the simulator's average margin; None if unknown


@dataclass(frozen=True)
class Aggregate:
    mean: Optional[float]  # None without fights
    n: int
    z: Optional[float]  # how far the mean is from 0 if every fight were fair
    percentile: Optional[float]  # 0...1: the share of runs like this that you were luckier than (Phi(z))
    label: Optional[str]
    health_luck: float  # the sum of the fights' health luck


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


def fight_luck(sim_results, result, damage) -> Optional[FightLuck]:
    """The luck of one fight, from the simulator's summary saved with it (`sim_summary.summarize_simulation`), the real
    `result` ("win" / "loss" / "draw") and the `damage` it dealt or took. None when it can't be told: the simulator
    errored or never ran, or the fight has no result."""
    if not isinstance(sim_results, dict) or result not in RESULTS:
        return None
    sim_results = known_odds(sim_results)
    margins = _count_map(sim_results.get("margins"))
    margin = real_margin(result, damage)
    if margins and margin is not None:
        total = sum(margins.values())
        below = sum(c for m, c in margins.items() if m < margin)
        above = sum(c for m, c in margins.items() if m > margin)
        expected = sum(m * c for m, c in margins.items()) / total
        return FightLuck((below - above) / total, BASIS_MARGIN, margin - expected)
    odds = _outcome_odds(sim_results, margins)
    if odds is None:
        return None
    win, tie, loss = odds
    luck = {"win": loss + tie, "draw": loss - win, "loss": -(win + tie)}[result]
    expected = expected_margin(sim_results, margins)
    health = margin - expected if margin is not None and expected is not None else None
    return FightLuck(max(-1.0, min(1.0, luck)), BASIS_OUTCOME, health)


def normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def fight_label(luck: Optional[float]) -> str:
    """"very unlucky" ... "very lucky" for one fight's luck."""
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


def aggregate(fights: Iterable) -> Aggregate:
    """The average luck of fights (anything with `.luck`, and `.health_luck` that may be None) and how remarkable it is:
    z = mean * sqrt(3n)."""
    fights = list(fights)
    n = len(fights)
    health = sum(f.health_luck for f in fights if getattr(f, "health_luck", None) is not None)
    if not n:
        return Aggregate(None, 0, None, None, None, 0.0)
    mean = sum(f.luck for f in fights) / n
    z = mean * math.sqrt(3 * n)
    return Aggregate(mean, n, z, normal_cdf(z), z_label(z), health)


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
