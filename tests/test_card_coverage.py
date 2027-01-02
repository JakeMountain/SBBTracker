"""
Every card in the pool can be simulated and drawn. A card the simulator doesn't play fights as plain stats (a character)
or does nothing (a treasure, spell or hero), silently. A new card, or a renamed id, fails this until it's added there.
See docs/data-sources.md, "Cards the simulator doesn't play".
"""
import tests  # noqa: F401  (isolates APPDATA first)

import csv
import subprocess
import sys
import unittest
from collections import defaultdict
from pathlib import Path

from sbbfight import CARDS

from sbbtracker.utils import asset_utils

CARD_FILE = Path(asset_utils.get_asset("CardFile.txt"))
CARDS_DIR = Path(asset_utils.application_path).joinpath("..", "cards")
KINDS = ("Character", "Hero", "Spell", "Treasure")

def pool():
    """(id, type, name) of every card in the pool, golden copies folded in."""
    seen = {}
    with open(CARD_FILE, encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="|"):
            card_id = row["Id"].replace("GOLDEN_", "")
            if row["InPool"] == "True" and card_id not in seen:
                seen[card_id] = (card_id, row["Type"], row["Name"])
    return list(seen.values())


class CardCoverageTest(unittest.TestCase):
    def test_every_card_in_the_pool_is_played_in_fights(self):
        """(The simulator itself lists the cards that do nothing in a fight: SHOP_ONLY in its rust/fight/src/combat.)"""
        missing = [f"{name} ({card_id})" for card_id, card_type, name in pool()
                   if card_type in KINDS and not (card_id in CARDS and CARDS[card_id].played)]
        self.assertEqual(missing, [], "cards the simulator would fight as plain stats or skip: add them to it")

    def test_the_simulator_has_this_versions_cards(self):
        tool = Path(__file__).parents[1].joinpath("sbbtracker", "SBBBattleSim", "rust", "tools", "gen_cards.py")
        done = subprocess.run([sys.executable, str(tool), "--check"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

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
