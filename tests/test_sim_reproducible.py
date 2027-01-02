"""The same fight with the same seed must end the same way: a replay is worked out again when it is opened, and a test that
compares two runs must not differ by chance."""
import tests  # noqa: F401  (isolates APPDATA first)

import json
import unittest

import sbbfight

# the composition of a real round-16 fight in which two Court Wizards tie (2026-12-07)
BOARD = json.loads('''{"me":{"characters":[{"id":"SBB_CHARACTER_MEDUSA","attack":4,"health":4,"golden":false,"cost":4,"position":1,"tribes":["evil","monster"],"quest_counter":-1},{"id":"SBB_CHARACTER_CUPID","attack":3,"health":11,"golden":false,"cost":5,"position":2,"tribes":["evil","fairy"],"quest_counter":-1},{"id":"SBB_CHARACTER_ROTTENAPPLETREE","attack":10,"health":42,"golden":true,"cost":5,"position":3,"tribes":["evil","treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_ROTTENAPPLETREE","attack":1,"health":19,"golden":false,"cost":5,"position":4,"tribes":["evil","treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_MEDUSA","attack":4,"health":4,"golden":false,"cost":4,"position":5,"tribes":["evil","monster"],"quest_counter":-1},{"id":"SBB_CHARACTER_PUMPKINKING","attack":11,"health":15,"golden":false,"cost":6,"position":6,"tribes":["evil","monster"],"quest_counter":-1},{"id":"SBB_CHARACTER_MONSTERLORD","attack":14,"health":14,"golden":false,"cost":6,"position":7,"tribes":["evil","monster"],"quest_counter":-1}],"treasures":["SBB_TREASURE_HERMES'BOOTS","SBB_TREASURE_RINGOFMETEORS","SBB_TREASURE_SCROLLOFTHEELDERS"],"hero":"SBB_HERO_FATE","spells":["SBB_SPELL_POISONAPPLE"],"level":6,"hand":[{"id":"SBB_CHARACTER_MONSTERLORD","attack":14,"health":14,"golden":false,"cost":6,"position":4,"tribes":["evil","monster"],"quest_counter":-1}]},"opp":{"characters":[{"id":"SBB_CHARACTER_BURNINGTREE","attack":8,"health":40,"golden":true,"cost":6,"position":1,"tribes":["evil","treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_ECHOWOODSHAMBLER","attack":1,"health":1,"golden":false,"cost":6,"position":2,"tribes":["treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_KINGTREE","attack":3,"health":26,"golden":false,"cost":6,"position":3,"tribes":["treant","good"],"quest_counter":-1},{"id":"SBB_CHARACTER_FORGEMASTERDWARF","attack":8,"health":8,"golden":false,"cost":6,"position":4,"tribes":["dwarf"],"quest_counter":-1},{"id":"SBB_CHARACTER_COURTWIZARD","attack":4,"health":2,"golden":false,"cost":4,"position":5,"tribes":["good","mage"],"quest_counter":-1},{"id":"SBB_CHARACTER_COURTWIZARD","attack":4,"health":2,"golden":false,"cost":4,"position":6,"tribes":["good","mage"],"quest_counter":-1},{"id":"SBB_CHARACTER_PUMPKINKING","attack":11,"health":11,"golden":false,"cost":6,"position":7,"tribes":["evil","monster"],"quest_counter":-1}],"treasures":["SBB_TREASURE_COMPACTMIRROR","SBB_TREASURE_RADIANTPRISM","SBB_TREASURE_THEHOLYGRAIL"],"hero":"SBB_HERO_HORDEDRAGON","spells":["SBB_SPELL_EENIEMEENIEMINEYMO"],"level":6,"hand":[]}}''')


class ReproducibleTest(unittest.TestCase):
    def test_same_seed_same_odds(self):
        first = sbbfight.simulate(BOARD, 2000, threads=3, seed=42)
        self.assertEqual(sbbfight.simulate(BOARD, 2000, threads=3, seed=42), first)
        self.assertNotEqual(sbbfight.simulate(BOARD, 2000, threads=3, seed=43).results, first.results)
        self.assertEqual(sum(result.count for result in first.results), 2000)

    def test_same_seed_same_fight(self):
        endings = [sbbfight.watch(BOARD, sbbfight.Watcher(), seed) for seed in (1, 1, 2, 3, 4)]
        self.assertEqual(endings[0], endings[1])
        self.assertTrue(any(ending != endings[0] for ending in endings[2:]))


if __name__ == '__main__':
    unittest.main()
