"""The same fight with the same random seed must end the same way, whatever the process's hash seed or memory
layout (ties between events used to follow memory addresses)."""
import tests  # noqa: F401  (isolates APPDATA first)

import json
import os
import subprocess
import sys
import unittest

SCRIPT = r'''
import json, random, sys
from sbbbattlesim.combat import fight
from sbbbattlesim.player import Player

# the composition of a real round-16 fight in which two Court Wizards tie (2026-12-07)
board = json.loads('{"me":{"characters":[{"id":"SBB_CHARACTER_MEDUSA","attack":4,"health":4,"golden":false,"cost":4,"position":1,"tribes":["evil","monster"],"quest_counter":-1},{"id":"SBB_CHARACTER_CUPID","attack":3,"health":11,"golden":false,"cost":5,"position":2,"tribes":["evil","fairy"],"quest_counter":-1},{"id":"SBB_CHARACTER_ROTTENAPPLETREE","attack":10,"health":42,"golden":true,"cost":5,"position":3,"tribes":["evil","treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_ROTTENAPPLETREE","attack":1,"health":19,"golden":false,"cost":5,"position":4,"tribes":["evil","treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_MEDUSA","attack":4,"health":4,"golden":false,"cost":4,"position":5,"tribes":["evil","monster"],"quest_counter":-1},{"id":"SBB_CHARACTER_PUMPKINKING","attack":11,"health":15,"golden":false,"cost":6,"position":6,"tribes":["evil","monster"],"quest_counter":-1},{"id":"SBB_CHARACTER_MONSTERLORD","attack":14,"health":14,"golden":false,"cost":6,"position":7,"tribes":["evil","monster"],"quest_counter":-1}],"treasures":["SBB_TREASURE_HERMES\'BOOTS","SBB_TREASURE_RINGOFMETEORS","SBB_TREASURE_SCROLLOFTHEELDERS"],"hero":"SBB_HERO_FATE","spells":["SBB_SPELL_POISONAPPLE"],"level":6,"hand":[{"id":"SBB_CHARACTER_MONSTERLORD","attack":14,"health":14,"golden":false,"cost":6,"position":4,"tribes":["evil","monster"],"quest_counter":-1}]},"opp":{"characters":[{"id":"SBB_CHARACTER_BURNINGTREE","attack":8,"health":40,"golden":true,"cost":6,"position":1,"tribes":["evil","treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_ECHOWOODSHAMBLER","attack":1,"health":1,"golden":false,"cost":6,"position":2,"tribes":["treant"],"quest_counter":-1},{"id":"SBB_CHARACTER_KINGTREE","attack":3,"health":26,"golden":false,"cost":6,"position":3,"tribes":["treant","good"],"quest_counter":-1},{"id":"SBB_CHARACTER_FORGEMASTERDWARF","attack":8,"health":8,"golden":false,"cost":6,"position":4,"tribes":["dwarf"],"quest_counter":-1},{"id":"SBB_CHARACTER_COURTWIZARD","attack":4,"health":2,"golden":false,"cost":4,"position":5,"tribes":["good","mage"],"quest_counter":-1},{"id":"SBB_CHARACTER_COURTWIZARD","attack":4,"health":2,"golden":false,"cost":4,"position":6,"tribes":["good","mage"],"quest_counter":-1},{"id":"SBB_CHARACTER_PUMPKINKING","attack":11,"health":11,"golden":false,"cost":6,"position":7,"tribes":["evil","monster"],"quest_counter":-1}],"treasures":["SBB_TREASURE_COMPACTMIRROR","SBB_TREASURE_RADIANTPRISM","SBB_TREASURE_THEHOLYGRAIL"],"hero":"SBB_HERO_HORDEDRAGON","spells":["SBB_SPELL_EENIEMEENIEMINEYMO"],"level":6,"hand":[]}}')
random.seed(42)
out = []
junk = [object() for _ in range(int(sys.argv[1]))]  # shifts memory addresses
for _ in range(150):
    r = fight(*(Player(id=k, **json.loads(json.dumps(d))) for k, d in board.items()))
    out.append((r.win_id, r.damage))
print(json.dumps(out))
'''


class ReproducibleTest(unittest.TestCase):
    def run_fights(self, hash_seed, junk):
        env = dict(os.environ, PYTHONHASHSEED=str(hash_seed))
        sim = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sbbtracker', 'SBBBattleSim')
        env['PYTHONPATH'] = sim + os.pathsep + env.get('PYTHONPATH', '')
        done = subprocess.run([sys.executable, '-c', SCRIPT, str(junk)], env=env, capture_output=True, text=True,
                              timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    def test_same_seed_same_fights(self):
        first = self.run_fights(0, 10)
        self.assertEqual(self.run_fights(1, 5000), first)
        self.assertEqual(self.run_fights(12345, 77), first)


if __name__ == '__main__':
    unittest.main()
