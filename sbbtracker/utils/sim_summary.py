"""Simulator results -> the numbers the overlay shows. No Qt, so it can be tested on its own."""
from collections import Counter


def summarize_simulation(results, playerid, healths=None):
    """
    Turn the simulator's fight results ([sbbfight.Result]: each result and how often it came up) into the overlay's
    numbers. `healths` maps player id -> health going into the fight; with it, also report how often the fight is lethal
    (like Bob's Buddy in Hearthstone Deck Tracker).
    """
    # every result's margin from your side (damage dealt, 0, minus damage taken) and how often it came up: the luck meter
    # (luck.py) ranks the real fight among them. About 30 entries a fight.
    margins, wins, losses = Counter(), Counter(), Counter()
    for result in results:
        won = result.win_id == playerid
        margins[0 if result.win_id is None else result.damage if won else -result.damage] += result.count
        if result.win_id is not None:
            (wins if won else losses)[result.damage] += result.count

    total = margins.total()

    def percent(count):
        return round(count / total * 100, 2)

    def mean_damage(side):
        return round(sum(damage * count for damage, count in side.items()) / side.total(), 1) if side else 0

    summary = {
        "margins": {int(margin): count for margin, count in sorted(margins.items())},
        "win-percent": percent(wins.total()),
        "tie-percent": percent(total - wins.total() - losses.total()),
        "loss-percent": percent(losses.total()),
        "win-dmg": mean_damage(wins),
        "loss-dmg": mean_damage(losses),
    }
    if healths:
        my_health = healths.get(playerid)
        opponent_health = next((health for pid, health in healths.items() if pid != playerid), None)
        if opponent_health:
            summary["lethal-win-percent"] = percent(
                sum(count for damage, count in wins.items() if damage >= opponent_health))
        if my_health:
            summary["lethal-loss-percent"] = percent(
                sum(count for damage, count in losses.items() if damage >= my_health))
    return summary


# The cards whose boards are about summoning: the overlay says how many characters came out
SUMMONERS = {
    'SBB_CHARACTER_PROSPERO', 'SBB_CHARACTER_BABYBEAR', 'SBB_CHARACTER_HUNGRYHUNGRYHIPPOCAMPUS',
    'SBB_CHARACTER_BLACKCAT', 'SBB_CHARACTER_PRINCESSPEEP', 'SBB_CHARACTER_WOMBATSINDISGUISE',
    'SBB_CHARACTER_TROJANDONKEY', 'SBB_CHARACTER_PUMPKINKING', 'SBB_CHARACTER_THREEBIGPIGS', 'SBB_CHARACTER_LOBO',
    'SBB_CHARACTER_LEAPFROG',  # Time Flies, which come out of the hand
}
# (what the simulator counts, its label, the cards it is shown for, only while their quest is open, a chance)
FIGURES = (
    ('summons', "Average Number of Summons", SUMMONERS, False, False),
    ('brave_princess_slays', "Brave Princess Slays", {'SBB_CHARACTER_QUESTINGPRINCESS'}, True, False),
    ('cinder_ella_spells', "Cinderella Quest Progress", {'SBB_CHARACTER_CINDER-ELLA'}, True, False),
    ('egg_broke', "Scrambled Egg Chance", {'SBB_CHARACTER_HUMPTYDUMPTY'}, False, True),
    ('hercules_damage', "Hercules Average Damage", {'SBB_CHARACTER_HERCULES'}, True, False),
    ('lancelot_done', "Lancelot Quest Completion", {'SBB_CHARACTER_LANCELOT'}, True, True),
    ('nutcracker_hits', "Nutcracker Quest Progress", {'SBB_CHARACTER_VENGEFULGODMOTHER'}, True, False),
    ('polywoggle_slew', "Poly Woggle Slay", {'SBB_CHARACTER_POLYWOGGLE'}, False, True),
    ('prized_pig_survived', "Prized Pig Survival", {'SBB_CHARACTER_PRIZEDPIG'}, False, True),
)


def card_figures(odds, playerid, side):
    """What the simulator counted for the cards of a player (`odds`: sbbfight.Odds, `side`: its board as simulated), as
    {label: text}: how far a quest gets, how likely an egg breaks, how many characters are summoned."""
    on_board = {character['id'] for character in side['characters']}
    with_hand = on_board | {character['id'] for character in side.get('hand') or []}
    on_quest = {character['id'] for character in side['characters'] if (character.get('quest_counter') or 0) > 0}
    counts = odds.counts[playerid]
    return {label: f"{round(counts[name] / odds.fights * 100, 1)}%" if chance else
            f"{round(counts[name] / odds.fights, 1)}"
            for name, label, cards, quest, chance in FIGURES if cards & (on_quest if quest else with_hand)}
