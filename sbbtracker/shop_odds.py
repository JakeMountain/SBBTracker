"""
The shop's odds: what each level's shop is made of, per tier (docs/shop-odds.md has the evidence; no Qt, so tests and
tools can use it).

From 15,304 logged draws: each shop slot is drawn on its own from every card of your level or lower that is in the
pool. Each character weighs the same, except level 6 characters, which weigh 2/3 (the old shared pool's 15 and 10
copies, kept as weights after the pool went away). Spells all weigh the same. The tier sizes are read from
CardFile.txt, so a card added to or taken out of the pool changes the odds without touching this file.
"""
import csv
import sys
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional


def card_file_path() -> Path:
    """assets/CardFile.txt, from source or the installed build (as asset_utils finds it, without its pandas import)."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / ".." / "assets" / "CardFile.txt"
    return Path(__file__).resolve().parents[1] / "assets" / "CardFile.txt"


TIERS = (2, 3, 4, 5, 6)
LEVELS = TIERS  # you are always level 2-6, and can be offered tiers up to your level
CHARACTER = "Character"
SPELL = "Spell"
WEIGHTS = {CHARACTER: {6: 2 / 3}, SPELL: {}}  # tier -> weight of each of its cards; 1 when not listed
XP_PER_LEVEL = 3  # every level up costs 3 XP (NextLevelXP is 3 at every level in the logs)
SPELLS_IN_SHOP = 1


def characters_in_shop(round_number: int) -> int:
    """A whole shop's characters: it follows the round, not your level (2,204 of 2,206 whole shops)."""
    return 3 if round_number <= 2 else 4 if round_number <= 6 else 5


@lru_cache(maxsize=None)
def pool_sizes(path: Optional[str] = None) -> Dict[str, Dict[int, int]]:
    """Card type -> tier -> how many cards of it the shop can offer (regular cards that CardFile.txt puts in the pool)."""
    sizes = {CHARACTER: {tier: 0 for tier in TIERS}, SPELL: {tier: 0 for tier in TIERS}}
    with open(path or card_file_path(), encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="|", quoting=csv.QUOTE_NONE):
            kind, level = row.get("Type"), row.get("Level", "")
            if (kind in sizes and row.get("InPool") == "True" and row.get("Golden or regular") == "Regular"
                    and level.isdigit() and int(level) in sizes[kind]):
                sizes[kind][int(level)] += 1
    return sizes


def weight(kind: str, tier: int) -> float:
    return WEIGHTS[kind].get(tier, 1.0)


def tier_shares(kind: str, level: int, sizes: Optional[Dict[str, Dict[int, int]]] = None,
                lowest_tier: int = TIERS[0]) -> Dict[int, float]:
    """Tier -> the chance one slot of that kind is that tier, at this level (tiers above your level: 0). lowest_tier
    takes the tiers under it out (Staff of the Old Toad, Pan's Shadow): the rest keep their odds among themselves."""
    pool = (sizes or pool_sizes())[kind]
    weights = {tier: pool[tier] * weight(kind, tier) if lowest_tier <= tier <= level else 0.0 for tier in TIERS}
    total = sum(weights.values())
    return {tier: w / total if total else 0.0 for tier, w in weights.items()}


def card_per_slot(kind: str, tier: int, level: int, sizes: Optional[Dict[str, Dict[int, int]]] = None,
                  lowest_tier: int = TIERS[0]) -> float:
    """The chance one slot of that kind holds one particular card of this tier, at this level."""
    sizes = sizes or pool_sizes()
    cards = sizes[kind].get(tier, 0)
    return tier_shares(kind, level, sizes, lowest_tier).get(tier, 0.0) / cards if cards else 0.0
