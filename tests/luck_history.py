"""
A made-up history for the luck meter: games whose fights have the simulator's margins (and, for some games, only its
win / tie / loss percentages, as saved before 4.21), with the real result drawn from the same odds ("fair") or pushed up
by `bias`. Run `python -m tests.luck_history <folder> [games]` to write one somewhere (never the tracker's own folder).
"""
import json
import random
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from sbbtracker.utils.sim_summary import summarize_simulation

STATS_HEADER = "StartingHero,EndingHero,Placement,Timestamp,+/-MMR,SessionId,Mode\n"
HEROES = ["SBB_HERO_GEPETTO", "SBB_HERO_GANDALF", "SBB_HERO_KRAMPUS", "SBB_HERO_BIGBADWOLF"]
RUNS = 400  # simulated runs per fight


class Run:
    """One simulated run, as the simulator reports it."""
    def __init__(self, win_id, damage):
        self.win_id, self.damage = win_id, damage


def draw_run(rng, win_chance, round_number):
    """One fight's outcome from `Me`'s side: a win, a loss or (rarely) a draw, with the damage it dealt."""
    roll = rng.random()
    if roll < 0.04:
        return Run(None, 0)
    damage = 2 + round_number + rng.randint(0, 8)
    return Run("Me" if rng.random() < win_chance else "Opp", damage)


def make_fight(rng, round_number, bias=0.0, with_margins=True):
    """(a `combat-info` entry, ...) for one fight: sim-results, then the real result drawn from the same odds (a higher
    win chance with `bias`) and, for the real margin, the same damage spread."""
    win_chance = rng.uniform(0.1, 0.9)
    runs = [draw_run(rng, win_chance, round_number) for _ in range(RUNS)]
    summary = summarize_simulation(runs, "Me")
    if not with_margins:
        del summary["margins"]
    real = draw_run(rng, min(0.99, win_chance + bias), round_number)
    result = "draw" if real.win_id is None else "win" if real.win_id == "Me" else "loss"
    board = {"characters": [], "treasures": [], "hero": rng.choice(HEROES), "spells": [], "level": 3, "hand": []}
    return {"Me": board, "Opp": dict(board, hero=rng.choice(HEROES)), "round": round_number, "result": result,
            "damage": real.damage, "sim-results": summary}


def write_history(folder, games=100, seed=1, bias=0.0, fights=10, old_share=0.0, modes=("Ranked",)):
    """Write `games` games into folder/stats.csv and folder/matches/, newest last. `old_share`: how many are saved
    without margins."""
    rng = random.Random(seed)
    folder = Path(folder)
    (folder / "matches").mkdir(parents=True, exist_ok=True)
    rows = []
    first_day = date(2026, 12, 8) - timedelta(days=max(1, games // 4))
    for number in range(games):
        old = rng.random() < old_share
        day = (first_day + timedelta(days=number // 4)).isoformat()
        mode = rng.choice(modes)
        session_id = f"luck-{number:05d}"
        combat = [make_fight(rng, round_number, bias, with_margins=not old) for round_number in range(1, fights + 1)]
        placement = rng.randint(1, 8)
        data = {"tracker-version": "4.21.0", "player-id": "Me", "match-id": session_id, "combat-info": combat,
                "placement": str(placement), "players": [], "game-mode": mode, "board-format": 2}
        (folder / "matches" / f"{session_id}.json").write_text(json.dumps(data))
        hero = rng.choice(["Geppetto", "Pup the Magic Dragon", "Krampus", "Big Bad Wolf"])
        rows.append(f"{hero},{hero},{placement},{day},{(5 - placement) * 10},{session_id},{mode}\n")
    (folder / "stats.csv").write_text(STATS_HEADER + "".join(rows))


if __name__ == "__main__":
    write_history(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 100)
