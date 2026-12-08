"""
What a saved match says about its fights beyond the boards, worked out from the health history in `players`.

Matches saved before 4.21 have no per-fight `result`. The game's health numbers still say who won: every player has
`healths[round]`, the health shown at the start of that round, so the health you lost in round R's fight shows at
`R + 1`. This module reads those, for three things the unit statistics (docs/specs/unit-stats.md) need:

* `infer_results`: win / loss / draw for each fight of a match without recorded results;
* `opponent_kinds`: whether an opponent was already dead ("ghost") when you fought it;
* `final_places`: where every player finished, for the boards of Part 4's "what goes with this unit".

No Qt, no pandas, no file access: it takes the match dict. Both the live game (game.py) and the history index use it.
"""
from typing import Optional


def player_healths(match: dict) -> dict:
    """{player id: {round: health}} from the match's `players`, ids stripped (names can end in a space)."""
    healths = {}
    for player in match.get("players") or ():
        if not isinstance(player, dict) or not isinstance(player.get("healths"), dict):
            continue
        by_round = {}
        for round_number, health in player["healths"].items():
            try:
                by_round[int(round_number)] = float(health)
            except (TypeError, ValueError):
                continue
        healths[str(player.get("player-id", "")).strip()] = by_round
    return healths


def _int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def fight_sides(combat: dict, me: str) -> tuple:
    """(your board, the opponent's id, the opponent's board) of one `combat-info` entry, ids stripped. Your board is
    None when the entry has no board of yours; the opponent is (None, None) for a fight with no readable opponent."""
    sides = {str(key).strip(): value for key, value in combat.items()
             if isinstance(value, dict) and isinstance(value.get("characters"), list)}
    mine = sides.pop(me, None)
    opponent, theirs = next(iter(sides.items()), (None, None))
    return mine, opponent, theirs


def is_ghost(healths: dict, opponent: Optional[str], round_number) -> bool:
    """True when the opponent's health at the start of the fight was 0 or less (their board still fights on)."""
    health = healths.get(opponent, {}).get(round_number) if round_number is not None else None
    return health is not None and health <= 0


def opponent_kinds(healths: dict, fights) -> list:
    """'ghost' or 'player' for each of `fights`, a list of (opponent id, round)."""
    return ["ghost" if is_ghost(healths, opponent, round_number) else "player" for opponent, round_number in fights]


def infer_results(healths: dict, me: str, fights, placement) -> list:
    """For each of `fights`, a list of (opponent id, round) in order, `{"result", "damage"}` or None when the health
    history can't say:

    * you lost health and they didn't: loss; they lost health and you didn't: win; neither lost any: draw;
    * both lost health, or a number is missing: unknown (None);
    * a ghost has no health left to lose, so no health lost by you is counted as a win (a draw against a ghost looks
      the same; draws are rare);
    * the last fight has no later health number: your placement says it (1st: win; any other place: you were knocked
      out in it, a loss)."""
    mine = healths.get(me, {})
    placement = _int(placement)
    results = []
    last = len(fights) - 1
    for index, (opponent, round_number) in enumerate(fights):
        results.append(_infer_one(healths, mine, opponent, round_number, placement, index == last))
    return results


def _lost(by_round: dict, round_number):
    """Whether the player lost health in round_number's fight; None when either number is missing."""
    before, after = by_round.get(round_number), by_round.get(round_number + 1)
    if before is None or after is None:
        return None
    return after < before


def _infer_one(healths, mine, opponent, round_number, placement, is_last):
    if round_number is None or round_number not in mine:
        return None
    theirs = healths.get(opponent, {})
    if round_number + 1 not in mine:
        if not is_last or placement is None:
            return None
        return {"result": "win", "damage": None} if placement == 1 else {"result": "loss", "damage": None}
    my_loss = _lost(mine, round_number)
    if is_ghost(healths, opponent, round_number):
        if my_loss:
            return {"result": "loss", "damage": int(mine[round_number] - mine[round_number + 1])}
        return {"result": "win", "damage": None}
    their_loss = _lost(theirs, round_number)
    if my_loss is None or their_loss is None or (my_loss and their_loss):
        return None
    if my_loss:
        return {"result": "loss", "damage": int(mine[round_number] - mine[round_number + 1])}
    if their_loss:
        return {"result": "win", "damage": int(theirs[round_number] - theirs[round_number + 1])}
    return {"result": "draw", "damage": 0}


def _elimination_index(by_round: dict) -> Optional[int]:
    """The first round whose recorded health is 0 or less (the round after the fight that knocked the player out);
    None for a player still alive in the last record."""
    for round_number in sorted(by_round):
        if by_round[round_number] <= 0:
            return round_number
    return None


def elimination_round(healths: dict, player: str) -> Optional[int]:
    """The round of the fight that knocked `player` out (None if still alive in the last record)."""
    index = _elimination_index(healths.get(player, {}))
    return None if index is None else index - 1


def final_places(healths: dict, me: str, placement) -> dict:
    """{player id: place} for everyone in the match, from the order they were knocked out. Yours is `placement`.

    Players knocked out in the same round share the average of the places they fill, and so do the players still
    alive in the last record (they outlasted you, or beat you to the end; the order among them isn't recorded).
    Empty when the match has no usable players or your placement."""
    placement = _int(placement)
    players = [player for player in healths if healths[player]]
    if me not in players or placement is None or not 1 <= placement <= len(players):
        return {}
    others = {}  # player -> when they were knocked out (infinity: not at all)
    for player in players:
        if player != me:
            index = _elimination_index(healths[player])
            others[player] = float("inf") if index is None else index
    free = [place for place in range(1, len(players) + 1) if place != placement]
    places = {me: float(placement)}
    position = 0
    for when in sorted(set(others.values()), reverse=True):
        group = [player for player, e in others.items() if e == when]
        taken = free[position:position + len(group)]
        position += len(group)
        for player in group:
            places[player] = sum(taken) / len(taken)
    return places
