"""
How your games go with each unit on your board (docs/specs/unit-stats.md). No Qt: the Units tab calls these from a
worker thread, and tests call them with a `HistoryIndex` built from hand-made matches.

Two measures per unit, and a third view:

* fight win rate: the fights with the unit on your board at the start, won / (won + lost), draws left out;
* endgame AVP: your average placement in the games with the unit on your final board;
* `conditional`: given a tier 6 unit on a final board, which other units go with a better average placement.

The numbers come from the history index (history_index.py), which holds each match's fights, boards and results,
worked out from the health history for matches saved before 4.21. All the functions share the filters of
`stats.PlayerStats.select`: `mode` (ALL_MODES: every mode but practice and group games), `start` / `end` ("YYYY-MM-DD",
inclusive), and `session_ids` for the "this session" filter. Games deleted from the history never count.
"""
import math
from dataclasses import dataclass, field
from typing import Optional

ALL_MODES = None  # the same value as stats.ALL_MODES (stats pulls in pandas; a test keeps them equal)

GOLDEN_MERGE, GOLDEN_SPLIT, GOLDEN_ONLY = "merge", "split", "golden-only"
GOLDEN_OPTIONS = (GOLDEN_MERGE, GOLDEN_SPLIT, GOLDEN_ONLY)

DEFAULT_MIN_FIGHTS = 20  # a row needs this many fights, or DEFAULT_MIN_GAMES endgame games
DEFAULT_MIN_GAMES = 5
# Unit rates swing with when a unit is usually on the board, so the tooltip splits them by stage.
STAGES = ((1, 4), (5, 8), (9, 12), (13, None))

TOP_TIER = 6
PRIOR_GAMES = 10  # weight of the anchor's own average in the shrinkage of a partner's average
PLACE_SPREAD = 2.3  # a placement's standard deviation, roughly
Z90 = 1.645


def stage_of(round_number) -> int:
    """The index in STAGES of a round."""
    for index, (first, last) in enumerate(STAGES):
        if round_number >= first and (last is None or round_number <= last):
            return index
    return 0


def stage_label(index: int) -> str:
    first, last = STAGES[index]
    return f"{first}+" if last is None else f"{first}-{last}"


@dataclass
class UnitRow:
    unit: str  # display name ("Mim (golden)" when golden copies are split off)
    fights: int  # fights with the unit on your board and a result, draws included
    wins: int
    losses: int
    draws: int
    fight_win_rate: Optional[float]  # wins / (wins + losses); None if both are 0
    draw_rate: Optional[float]  # draws / fights
    vs_average: Optional[float]  # fight_win_rate minus your own rate in the rounds the unit appeared in
    endgame_games: int  # games where the unit was on your final board
    endgame_avp: Optional[float]  # mean placement over those games
    endgame_top4: Optional[float]  # share of those games in the top 4
    endgame_wins: int  # first places among those games
    stages: list = field(default_factory=list)  # (wins, losses, draws) for each of STAGES


def _empty_row(name) -> UnitRow:
    return UnitRow(name, 0, 0, 0, 0, None, None, None, 0, None, None, 0, [[0, 0, 0] for _ in STAGES])


def _rate(wins, losses):
    return wins / (wins + losses) if wins + losses else None


def _golden_args(golden: str):
    if golden not in GOLDEN_OPTIONS:
        raise ValueError(f"golden must be one of {GOLDEN_OPTIONS}, not {golden!r}")
    return (True if golden == GOLDEN_ONLY else None), golden == GOLDEN_SPLIT


def _name(unit, golden_flag, split):
    return f"{unit} (golden)" if split and golden_flag else unit


def compute(index, *, mode=ALL_MODES, start=None, end=None, session_ids=None, golden: str = GOLDEN_MERGE,
            min_fights: int = DEFAULT_MIN_FIGHTS, min_games: int = DEFAULT_MIN_GAMES) -> list:
    """A `UnitRow` for every unit seen on your board, unsorted. Rows with fewer than `min_fights` fights and fewer
    than `min_games` endgame games are left out (the top of the list would be units seen twice and won twice). A unit
    counts once per board, however many copies of it. `golden`: "merge" (golden copies count as the unit), "split"
    (a row each) or "golden-only"."""
    only_golden, split = _golden_args(golden)
    filters = dict(mode=mode, start=start, end=end, session_ids=session_ids)
    per_round = index.fight_results_by_unit_round(golden=only_golden, split_golden=split, **filters)
    your_rate = {row["round"]: _rate(row["wins"], row["losses"]) for row in index.fight_results_by_round(**filters)}
    endgame = {_name(row["unit"], row.get("golden"), split): row
               for row in index.endgame_by_unit(golden=only_golden, split_golden=split, **filters)}

    rows = {}
    expected = {}  # unit -> [your rate weighted by the unit's decided fights per round, decided fights]
    for row in per_round:
        name = _name(row["unit"], row.get("golden"), split)
        unit = rows.get(name)
        if unit is None:
            unit = rows[name] = _empty_row(name)
            expected[name] = [0.0, 0]
        unit.fights += row["fights"]
        unit.wins += row["wins"]
        unit.losses += row["losses"]
        unit.draws += row["draws"]
        stage = unit.stages[stage_of(row["round"] if row["round"] is not None else 0)]
        stage[0] += row["wins"]
        stage[1] += row["losses"]
        stage[2] += row["draws"]
        decided = row["wins"] + row["losses"]
        if decided and your_rate.get(row["round"]) is not None:
            expected[name][0] += your_rate[row["round"]] * decided
            expected[name][1] += decided
    for name, row in endgame.items():
        unit = rows.get(name)
        if unit is None:
            unit = rows[name] = _empty_row(name)
            expected[name] = [0.0, 0]
        unit.endgame_games = row["games"]
        unit.endgame_avp = row["avp"]
        unit.endgame_top4 = row["top4"] / row["games"] if row["games"] else None
        unit.endgame_wins = row["wins"]

    result = []
    for name, unit in rows.items():
        if unit.fights < min_fights and unit.endgame_games < min_games:
            continue
        unit.fight_win_rate = _rate(unit.wins, unit.losses)
        unit.draw_rate = unit.draws / unit.fights if unit.fights else None
        weighted, decided = expected[name]
        if unit.fight_win_rate is not None and decided:
            unit.vs_average = unit.fight_win_rate - weighted / decided
        unit.stages = [tuple(stage) for stage in unit.stages]
        result.append(unit)
    return result


def sort_rows(rows: list, key: str, descending: bool = True) -> list:
    """Rows sorted by a `UnitRow` field. A row without a value for it (a unit with no fights has no win rate) goes
    last either way; ties keep the unit name's order."""
    rows = sorted(rows, key=lambda row: row.unit)
    have = [row for row in rows if getattr(row, key) is not None]
    missing = [row for row in rows if getattr(row, key) is None]
    have.sort(key=lambda row: getattr(row, key), reverse=descending)
    return have + missing


def result_counts(index, *, mode=ALL_MODES, start=None, end=None, session_ids=None) -> dict:
    """How much of the history the numbers rest on: `fights` in all, those with a result `recorded` or `inferred`
    from the health history, and the `games` with any."""
    return index.fight_result_counts(mode=mode, start=start, end=end, session_ids=session_ids)


# ----- Part 4: what goes with a tier 6 unit -----

@dataclass
class PartnerRow:
    unit: str
    games_with: int
    avp_with: float
    games_without: int
    avp_without: float
    change: float  # avp_without - avp_with, in places; positive is better with the unit
    adjusted_change: float  # the same after pulling avp_with toward the anchor's own average
    margin: float  # half-width of the rough 90% range of `change`

    @property
    def uncertain(self) -> bool:
        """The 90% range of the change includes 0: it may be nothing."""
        return abs(self.change) <= self.margin


def tier6_units() -> list:
    """The display names of the tier 6 characters, sorted: the units Part 4 takes as the anchor."""
    from sbbtracker.utils import asset_utils
    return sorted(name for name, tier in asset_utils.character_tiers().items() if tier == TOP_TIER)


def anchor_summary(index, anchor: str, *, include_opponents=True, mode=ALL_MODES, start=None, end=None,
                   session_ids=None) -> tuple:
    """(boards, average place) of the final boards with `anchor`: the header of the partner view."""
    boards = index.final_boards(anchor, include_opponents=include_opponents, mode=mode, start=start, end=end,
                                session_ids=session_ids)
    return len(boards), (sum(board["place"] for board in boards) / len(boards) if boards else None)


def conditional(index, anchor: str, *, include_opponents=True, partners_tier6_only=False, min_games=5,
                prior_games=PRIOR_GAMES, mode=ALL_MODES, start=None, end=None, session_ids=None) -> list:
    """For each other unit U on a final board with `anchor`: how those boards place with U and without it.

    The boards are your final boards, plus (with `include_opponents`) every opponent's final board you saw, placed by
    the order everyone was knocked out (tied eliminations share their average place). A unit counts once per board,
    golden or not. Only units on at least `min_games` boards with the anchor are listed, and only if some board has the
    anchor without it. `adjusted_change` pulls the average with U toward the anchor's overall average, as if
    `prior_games` boards at that average were added, so a pair seen three times can't top the list. Best first by
    `adjusted_change`. It shows association, not cause: units that share a build show up together."""
    boards = index.final_boards(anchor, include_opponents=include_opponents, mode=mode, start=start, end=end,
                                session_ids=session_ids)
    if not boards:
        return []
    total_places = sum(board["place"] for board in boards)
    anchor_avp = total_places / len(boards)
    with_unit = {}  # unit -> [boards, places]
    for board in boards:
        for unit in board["units"]:
            if unit != anchor:
                count = with_unit.setdefault(unit, [0, 0.0])
                count[0] += 1
                count[1] += board["place"]
    allowed = set(tier6_units()) if partners_tier6_only else None
    rows = []
    for unit, (n_with, place_with) in with_unit.items():
        n_without = len(boards) - n_with
        if n_with < min_games or n_without < 1 or (allowed is not None and unit not in allowed):
            continue
        avp_with = place_with / n_with
        avp_without = (total_places - place_with) / n_without
        shrunk = (n_with * avp_with + prior_games * anchor_avp) / (n_with + prior_games)
        margin = Z90 * PLACE_SPREAD * math.sqrt(1 / n_with + 1 / n_without)
        rows.append(PartnerRow(unit, n_with, avp_with, n_without, avp_without, avp_without - avp_with,
                               avp_without - shrunk, margin))
    rows.sort(key=lambda row: (-row.adjusted_change, row.unit))
    return rows
