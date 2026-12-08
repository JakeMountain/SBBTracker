"""Simulator results -> the numbers the overlay shows. No Qt, so it can be tested on its own."""
from collections import Counter, defaultdict
from statistics import mean


def summarize_simulation(results, playerid, healths=None):
    """
    Turn the simulator's fight results into the overlay's numbers. `healths` maps player id -> health going into
    the fight; with it, also report how often the fight is lethal (like Bob's Buddy in Hearthstone Deck Tracker).
    """
    aggregated_results = defaultdict(list)
    for result in results:
        aggregated_results[result.win_id].append(result.damage)

    opponents = set(aggregated_results.keys()) - {playerid, None}
    win_damages = aggregated_results.get(playerid, [])
    tie_damages = aggregated_results.get(None, [])
    loss_damages = aggregated_results[opponents.pop()] if opponents else []

    total = len(results)
    # every run's margin from your side (damage dealt, 0, minus damage taken) and how often it came up: the luck meter
    # (luck.py) ranks the real fight among them. About 30 entries a fight.
    margins = Counter()
    for result in results:
        margins[0 if result.win_id is None else result.damage if result.win_id == playerid else -result.damage] += 1
    summary = {
        "margins": {int(margin): count for margin, count in sorted(margins.items())},
        "win-percent": round(len(win_damages) / total * 100, 2),
        "tie-percent": round(len(tie_damages) / total * 100, 2),
        "loss-percent": round(len(loss_damages) / total * 100, 2),
        "win-dmg": round(mean(win_damages), 1) if win_damages else 0,
        "loss-dmg": round(mean(loss_damages), 1) if loss_damages else 0,
    }
    if healths:
        my_health = healths.get(playerid)
        opponent_health = next((health for pid, health in healths.items() if pid != playerid), None)
        if opponent_health:
            summary["lethal-win-percent"] = round(
                sum(damage >= opponent_health for damage in win_damages) / total * 100, 2)
        if my_health:
            summary["lethal-loss-percent"] = round(
                sum(damage >= my_health for damage in loss_damages) / total * 100, 2)
    return summary
