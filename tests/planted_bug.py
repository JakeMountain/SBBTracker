"""
Two simulator bugs put back for the fight replay's tests. They need a fight of the fixture log that the simulator gets
wrong, and the one they were written around (fight 21: a Shoulder Faeries out of Wombats in Disguise, 35/14 in the
log) replays cleanly since the simulator got it right. With the old Shoulder Faeries, which took the strongest Evil's
Attack in place of all its Attack (and so dropped the Wombats' buff), it is 16/14 at step 8 again: the step, the card
and the numbers those tests (and the window's pixel snapshot) check. And with the old Three of Swords (Ring of Rage:
+3 Attack for slot 1 only, so the opponent's Pigs are 3/3) the simulator goes on for two steps after the log ends, the
case of step lists of different lengths those tests also cover. Use it as a module fixture:

    def setUpModule(): planted_bug.plant()
    def tearDownModule(): planted_bug.remove()
"""
from sbbbattlesim.action import ActionReason, Aura, Buff
from sbbbattlesim.characters import SBB_CHARACTER_GOODANDEVILSISTERS as faeries
from sbbbattlesim.treasures import SBB_TREASURE_SURGINGSTONE as three_of_swords
from sbbbattlesim.utils import Tribe

_fixed = faeries.FairyBuffOnSummon.handle, three_of_swords.TreasureType.__init__


def _old_three_of_swords(self, *args, **kwargs):
    _fixed[1](self, *args, **kwargs)
    self.aura = Aura(reason=ActionReason.RING_OF_RAGE, source=self, attack=3 * (self.multiplier + 1),
                     _lambda=lambda char: char.position == 1)


def _old_handle(self, summoned_characters, stack, *args, **kwargs):
    if self.source not in summoned_characters:
        return
    player = self.source.player
    highest_attack_evil = max([char.attack for char in player.valid_characters(
        _lambda=lambda char: Tribe.EVIL in char.tribes)] + [0])
    highest_health_good = max([char.health for char in player.valid_characters() if Tribe.GOOD in char.tribes] + [0])
    multiplier = 2 if self.source.golden else 1
    Buff(reason=ActionReason.SHOULDER_FAIRY_BUFF, source=self.source, targets=[self.source],
         attack=highest_attack_evil * multiplier - (self.source.attack if highest_attack_evil > 0 else 0),
         health=highest_health_good * multiplier - (self.source.health if highest_health_good > 0 else 0),
         temp=False).resolve()


_planted = 0


def plant():
    global _planted
    _planted += 1
    faeries.FairyBuffOnSummon.handle = _old_handle
    three_of_swords.TreasureType.__init__ = _old_three_of_swords


def remove():
    global _planted
    _planted -= 1
    if _planted <= 0:
        _planted = 0
        faeries.FairyBuffOnSummon.handle, three_of_swords.TreasureType.__init__ = _fixed
