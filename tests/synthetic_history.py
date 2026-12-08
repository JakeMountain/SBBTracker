"""
A made-up match history for the unit statistics: eight-player games with boards that really decide who wins, so the
numbers have something to show (some units are strong, some weak, some go together).

    from tests.synthetic_history import write_history
    write_history(folder, games=1000)          # folder/stats.csv and folder/matches/<game id>.json

Run as a script to write a history somewhere (never the tracker's own folder):
    python -m tests.synthetic_history <folder> [games]

Half the games are saved the old way (the log's card names, no `result`, no `board-format`), half like 4.21 and later.
"""
import json
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

PLAYERS = 8
STATS_HEADER = "StartingHero,EndingHero,Placement,Timestamp,+/-MMR,SessionId,Mode\n"
HEROES = ["SBB_HERO_LOKI", "SBB_HERO_MERLIN", "SBB_HERO_GWEN", "SBB_HERO_ZEUS"]


def _cards(rng):
    """(display name, SBB id, tier, power) of the characters that can be bought. Power is the made-up truth the games
    are decided by."""
    from sbbtracker.utils import asset_utils
    cards = []
    for name, tier in asset_utils.character_tiers().items():
        log_name = name.replace(" ", "")
        cards.append((name, log_name, asset_utils.get_card_content_id(log_name), tier, rng.gauss(0, 0.6)))
    return sorted(cards)


def _board(units, hero, level, old_format, round_number):
    return {"characters": [{"id": log_name if old_format else sbb_id, "attack": 2 + tier, "health": 2 + tier,
                            "golden": golden, "cost": tier, "position": position + 1, "tribes": [],
                            "quest_counter": 0} for position, (_, log_name, sbb_id, tier, _, golden)
                           in enumerate(units)],
            "treasures": [], "hero": hero, "spells": [], "level": level, "hand": []}


def make_game(rng, cards, number, old_format, day, mode="Ranked"):
    """(stats.csv row values, match dict) of one game."""
    names = ["Me"] + [f"Opp{n}" for n in range(1, PLAYERS)]
    heroes = {name: rng.choice(HEROES) for name in names}
    boards = {name: [] for name in names}
    health = {name: 40 for name in names}
    healths = {name: {0: 40, 1: 40} for name in names}
    out_order = []  # players in the order they were knocked out
    combat = []
    me_out = False
    round_number = 0
    while not me_out and len(out_order) < PLAYERS - 1:
        round_number += 1
        for name in names:
            if health[name] <= 0:
                continue
            tiers = min(6, 2 + round_number // 2)
            pool = [card for card in cards if card[3] <= tiers]
            board = boards[name]
            while len(board) < min(7, 2 + round_number // 2):
                board.append(rng.choice(pool) + (rng.random() < 0.1,))
            if rng.random() < 0.5 and board:
                board[rng.randrange(len(board))] = rng.choice(pool) + (rng.random() < 0.1,)
        alive = [name for name in names if health[name] > 0]
        rng.shuffle(alive)
        dead = [name for name in names if health[name] <= 0]
        pairs = [(alive[i], alive[i + 1]) for i in range(0, len(alive) - 1, 2)]
        if len(alive) % 2:
            pairs.append((alive[-1], rng.choice(dead) if dead else alive[0]))  # a ghost (or nobody)
        lost = {}
        for first, second in pairs:
            strength = {name: sum(card[4] + card[3] * 0.15 for card in boards[name]) for name in (first, second)}
            chance = 1 / (1 + math.exp(-(strength[first] - strength[second]) * 1.3))
            winner, loser = (first, second) if rng.random() < chance else (second, first)
            draw = rng.random() < 0.06
            if not draw and health[loser] > 0:
                lost[loser] = 2 + round_number
            if "Me" in (first, second):
                opponent = second if first == "Me" else first
                level = min(6, 1 + round_number // 2)
                entry = {"Me": _board(boards["Me"], heroes["Me"], level, old_format, round_number),
                         opponent + (" " if old_format else ""): _board(boards[opponent], heroes[opponent], level,
                                                                          old_format, round_number),
                         "round": round_number}
                if not old_format:
                    entry.update({"result": "draw" if draw else "win" if winner == "Me" else "loss",
                                  "damage": 0 if draw else 2 + round_number,
                                  "opponent-kind": "ghost" if health[opponent] <= 0 else "player"})
                combat.append(entry)
        for name, damage in lost.items():
            health[name] -= damage
        for name in names:
            healths[name][round_number + 1] = health[name]
            if health[name] <= 0 and name not in out_order:
                out_order.append(name)
        me_out = health["Me"] <= 0
    placement = PLAYERS - out_order.index("Me") if me_out else 1
    if not old_format and combat and "result" in combat[-1]:
        combat[-1]["result"] = "win" if placement == 1 else "loss"
    players = [{"player-id": name + (" " if old_format and name != "Me" else ""), "heroes": [heroes[name]],
                "healths": {str(k): v for k, v in healths[name].items()}, "xps": {}} for name in names]
    session_id = f"synthetic-{number:05d}"
    data = {"tracker-version": "4.20.0" if old_format else "4.21.0", "player-id": "Me", "match-id": session_id,
            "combat-info": combat, "placement": str(placement), "players": players, "game-mode": mode}
    if not old_format:
        data["board-format"] = 2
    return (heroes["Me"], placement, day, session_id, mode), data


def write_history(folder, games=100, seed=1, old_share=0.5):
    """Write `games` games into folder/stats.csv and folder/matches/, newest last."""
    rng = random.Random(seed)
    cards = _cards(rng)
    folder = Path(folder)
    (folder / "matches").mkdir(parents=True, exist_ok=True)
    rows = []
    first_day = date(2026, 12, 8) - timedelta(days=max(1, games // 4))
    for number in range(games):
        old = rng.random() < old_share
        day = (first_day + timedelta(days=number // 4)).isoformat()
        mode = "Ranked" if rng.random() < 0.9 else rng.choice(["Practice", "Group", "SBB99"])
        (hero, placement, day, session_id, mode), data = make_game(rng, cards, number, old, day, mode)
        (folder / "matches" / f"{session_id}.json").write_text(json.dumps(data))
        rows.append(f"{hero},{hero},{placement},{day},{(5 - placement) * 10},{session_id},{mode}\n")
    (folder / "stats.csv").write_text(STATS_HEADER + "".join(rows))


if __name__ == "__main__":
    write_history(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 100)
