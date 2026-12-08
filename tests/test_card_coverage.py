"""
Every card in the pool can be simulated and drawn. A card the simulator has no class for fights as plain stats (a
character) or does nothing (a treasure, spell or hero), silently. That's right only for cards with no effect during
a fight, which are listed here with why. A new card, or a renamed id, fails this until it's implemented or listed.
See docs/data-sources.md, "Cards with no simulator class".
"""
import tests  # noqa: F401  (isolates APPDATA first)

import csv
import unittest
from collections import defaultdict
from pathlib import Path

import sbbbattlesim  # noqa: F401  (registers every card class)
from sbbbattlesim.characters import registry as characters
from sbbbattlesim.heroes import registry as heroes
from sbbbattlesim.spells import registry as spells
from sbbbattlesim.treasures import registry as treasures

from sbbtracker.utils import asset_utils

CARD_FILE = Path(asset_utils.get_asset("CardFile.txt"))
CARDS_DIR = Path(asset_utils.application_path).joinpath("..", "cards")

SHOP_ONLY = "acts in the shop only"
IN_STATS = "its effect is already in the logged stats"

NO_FIGHT_EFFECT = {
    "SBB_SPELL_BLAZEOFGLORY": IN_STATS + " (+10 attack this brawl, cast in the shop)",
    "SBB_TREASURE_GREATLIBRARYCARD": SHOP_ONLY,  # Big Book of Spells
    "SBB_TREASURE_SKIPSPUZZLECUBE": SHOP_ONLY,  # Skip's Skipping Stone
    "SBB_TREASURE_PIRATESHIP": "acts after a won fight",  # Krampus' Sleigh
    "SBB_TREASURE_POTIONCAULDRON": "buffs on spells cast directly on a character: no fight spell does that",
    "SBB_HERO_POTIONMASTER": "as Boiling Beaker",
    "SBB_HERO_OLDGRANNY": IN_STATS + " (Big Bad Wolf's +5/+5; a summon may miss it)",
    "SBB_HERO_BLACKKNIGHT": "Kidnap's copy arrives after the fight",
    **{hero: SHOP_ONLY for hero in (
        "SBB_HERO_HORDEDRAGON", "SBB_HERO_APOCALYPSE", "SBB_HERO_GOLDILOCKS2", "SBB_HERO_GWEN", "SBB_HERO_KINGMIDAS",
        "SBB_HERO_LOKI", "SBB_HERO_MADCATTER", "SBB_HERO_MASK", "SBB_HERO_MORGANLEFAY", "SBB_HERO_CARDCHEAT",
        "SBB_HERO_PETERPAN", "SBB_HERO_MAIDMARIAN", "SBB_HERO_PIEDPIPER", "SBB_HERO_PUFFY",
        "SPK_HERO_LUCKYLEPRECHAUN", "SBB_HERO_SHAREBEAR", "SBB_HERO_SIRGALAHAD", "SBB_HERO_SKIP,THETIMESKIPPER",
        "SBB_HERO_THEGREEDCURSED", "SBB_HERO_SEER", "SBB_HERO_WONDERWADDLE", "SBB_HERO_BIGDEAL",
        "SBB_HERO_ZIPPYTHEZOMBEE")},
}


def pool():
    """(id, type, name) of every card in the pool, golden copies folded in."""
    seen = {}
    with open(CARD_FILE, encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="|"):
            card_id = row["Id"].replace("GOLDEN_", "")
            if row["InPool"] == "True" and card_id not in seen:
                seen[card_id] = (card_id, row["Type"], row["Name"])
    return list(seen.values())


def has_class(card_id, card_type):
    registry = {"Character": characters, "Hero": heroes, "Spell": spells, "Treasure": treasures}.get(card_type)
    return registry is not None and card_id in registry


class CardCoverageTest(unittest.TestCase):
    def test_every_card_in_the_pool_is_simulated_or_listed(self):
        missing = [f"{name} ({card_id})" for card_id, card_type, name in pool()
                   if not has_class(card_id, card_type) and card_id not in NO_FIGHT_EFFECT]
        self.assertEqual(missing, [], "cards the simulator would fight as plain stats or skip: implement them, or "
                                      "list them in NO_FIGHT_EFFECT if they do nothing during a fight")

    def test_the_list_holds_no_implemented_cards(self):
        types = {card_id: card_type for card_id, card_type, _ in pool()}
        stale = [card_id for card_id in NO_FIGHT_EFFECT if card_id in types and has_class(card_id, types[card_id])]
        self.assertEqual(stale, [], "implemented now: take them off NO_FIGHT_EFFECT")

    def test_shared_names_resolve_to_one_id(self):
        """The log gives only a card's name, and some names belong to more than one id (Statue, Cat ...): the
        first row in CardFile.txt wins. It must at least be one of them."""
        ids_by_name = defaultdict(set)
        for card_id, _, name in pool():
            ids_by_name[name.replace(" ", "")].add(card_id)
        for name, ids in ids_by_name.items():
            if len(ids) > 1:
                with self.subTest(name=name):
                    self.assertIn(asset_utils.get_card_content_id(name), ids)

    @unittest.skipUnless(CARDS_DIR.joinpath("SBB_HERO_GWEN.png").exists(), "no card art (cards/ isn't in git)")
    def test_every_card_in_the_pool_has_art(self):
        missing = [f"{name} ({card_id})" for card_id, _, name in pool()
                   if not CARDS_DIR.joinpath(card_id + ".png").exists()]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
