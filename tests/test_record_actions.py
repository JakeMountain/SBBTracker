import tests  # noqa: F401  (isolates APPDATA first)

import random
import struct
import unittest
import uuid

from sbbtracker.parsers import record_actions, record_parser

# Built here, never copied from a real game: real record files hold players' names and account ids.
PREAMBLE = (b"ClientVersion:[0.74.16]|TransportVersion:[0.16.9]|"
            b"CardDatabaseVersion:[cardFile_1667806682820_set1only]\n")
CARDS = {51: "Geppetto", 75: "Loki", 100: "Black Cat", 200: "Fireball", 300: "Bad Moon"}
ZONE_IDS = {name: zone for zone, name in record_actions.ZONES.items()}


def string(text):
    return struct.pack("<i", len(text)) + text.encode("utf-16-le")


def action(action_id, payload, timestamp=0):
    return struct.pack("<Hq", action_id, timestamp) + payload


def guid():
    return uuid.uuid4().bytes


def add_player(player_id, name, hero_guid, hero):
    return action(0x02, struct.pack("<8i", 40, 2, 0, 3, 1, 1, 0, 0) + struct.pack("<H", 0x7FFF) + string(player_id)
                  + string(name) + b"\x01" + hero_guid + struct.pack("<i", hero))


def create(card, template, zone, slot=0, cost=2, attack=1, health=1):
    # The fields after health (the owner's account id and more) aren't read; some stand-in bytes follow.
    return action(0x0B, card + struct.pack("<i", template) + bytes(7) + bytes([ZONE_IDS[zone]])
                  + struct.pack("<4i", slot, cost, attack, health) + b"\x01\x00\x00\x00" + string("A" * 32))


def remove(card):
    return action(0x0C, card)


def move(card):
    return action(0x0D, card + b"\x01\x00\x00\x00\x02\x00\x00\x00")  # (the new place, not read)


def cast(spell, target=bytes(16)):
    return action(0x0E, spell + target)


def fx(name, source, targets):
    return action(0x17, source + string(name) + b"\x00" + struct.pack("<i", len(targets)) + b"".join(targets))


def death(card):
    return action(0x1B, card)


def unknown(rng, size=60):
    """An action that isn't decoded, its bytes full of action ids that are."""
    body = bytearray()
    while len(body) < size:
        body += rng.choice([b"\x0c\x00", b"\x1b\x00" + bytes(8), b"\x0e\x00\x01" + bytes(7), bytes(9), guid(),
                            bytes(rng.randrange(256) for _ in range(rng.randrange(1, 12)))])
    return action(0x20, bytes(body))


def decode(body, transport=b"0.16.9"):
    return record_actions.decode(PREAMBLE.replace(b"0.16.9", transport) + body, CARDS)


def summary(events):
    return [(e.action, e.card) for e in events]


class TestRecordActions(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(1)
        self.hero, self.their_hero, self.cat, self.ball, self.moon = (guid() for _ in range(5))

    def game(self):
        """A game's card actions, each followed by an action that isn't decoded, and what they decode to."""
        actions = [
            (add_player("A" * 32, "Me", self.hero, 51), ("ActionAddPlayer", self.hero)),
            (create(self.their_hero, 75, "Hero", cost=0, attack=0, health=40), ("ActionCreateCard", self.their_hero)),
            (create(self.cat, 100, "Shop", slot=2), ("ActionCreateCard", self.cat)),
            (fx("FX_SHOPROLL_ENTER_01", self.cat, [self.cat]), ("ActionPlayFX", self.cat)),
            (move(self.cat), ("ActionMoveCard", self.cat)),
            (create(self.ball, 200, "Spell", cost=3, attack=0, health=0), ("ActionCreateCard", self.ball)),
            (cast(self.ball, self.cat), ("ActionCastSpell", self.ball)),
            (create(self.moon, 300, "Treasure", cost=0, attack=0, health=0), ("ActionCreateCard", self.moon)),
            (cast(self.moon), ("ActionCastSpell", self.moon)),
            (fx("FX_HEROLEVELUP_01", self.hero, [self.hero]), ("ActionPlayFX", self.hero)),
            (fx("FX_ATTACK", self.cat, [self.their_hero, self.hero]), ("ActionPlayFX", self.cat)),
            (death(self.cat), ("ActionDeath", self.cat)),
            (remove(self.ball), ("ActionRemoveCard", self.ball)),
            (death(self.their_hero), ("ActionDeath", self.their_hero)),
        ]
        body = b"".join(raw + unknown(self.rng) for raw, _ in actions)
        return body, [expected for _, expected in actions]

    def test_decodes_every_action_in_order_and_nothing_else(self):
        body, expected = self.game()
        self.assertEqual(summary(decode(body)), expected)

    def test_fields(self):
        body, _ = self.game()
        events = decode(body)
        created = {e.card: e.fields for e in events if e.action == "ActionCreateCard"}
        self.assertEqual(created[self.cat], {"guid": self.cat, "template": 100, "zone": "Shop", "slot": 2,
                                             "cost": 2, "attack": 1, "health": 1})
        self.assertEqual(created[self.their_hero]["zone"], "Hero")
        casts = [e.fields for e in events if e.action == "ActionCastSpell"]
        self.assertEqual(casts, [{"spell": self.ball, "target": self.cat},
                                 {"spell": self.moon, "target": record_actions.ZERO_GUID}])
        attack = [e.fields for e in events if e.action == "ActionPlayFX"][-1]
        self.assertEqual(attack, {"source": self.cat, "fx": "FX_ATTACK", "targets": [self.their_hero, self.hero]})

    def test_your_hero_is_known_from_its_player_block(self):
        # Your own hero gets no ActionCreateCard: without the player block, its fx would be dropped.
        events = decode(add_player("A" * 32, "Me", self.hero, 51) + fx("FX_HEROLEVELUP_01", self.hero, [self.hero]))
        self.assertEqual(summary(events), [("ActionAddPlayer", self.hero), ("ActionPlayFX", self.hero)])
        self.assertEqual(events[0].fields["template"], 51)

    def test_cards_never_created_are_not_actions(self):
        stranger = guid()
        body = (create(self.cat, 100, "Char") + remove(stranger) + move(stranger) + death(stranger) + cast(stranger)
                + cast(self.cat, stranger) + fx("FX_ATTACK", stranger, []) + death(self.cat))
        self.assertEqual(summary(decode(body)), [("ActionCreateCard", self.cat), ("ActionDeath", self.cat)])

    def test_cards_that_dont_exist_are_not_created(self):
        unknown_template = create(self.cat, 999, "Char")
        bad_zone = action(0x0B, self.cat + struct.pack("<i", 100) + bytes(7) + b"\x09" + bytes(16))
        body = unknown_template + bad_zone
        self.assertEqual(decode(body), [])

    def test_offsets_are_in_the_file(self):
        body = create(self.cat, 100, "Char")
        self.assertEqual(decode(bytes(5) + body)[0].offset, len(PREAMBLE) + 5)

    def test_only_checked_transport_versions(self):
        with self.assertRaises(record_parser.UnsupportedVersion):
            decode(create(self.cat, 100, "Char"), transport=b"0.17.0")
        with self.assertRaises(record_parser.RecordFileError):
            record_actions.decode(b"not a record file", CARDS)


class TestValidateAgainstLog(unittest.TestCase):
    LOG = [
        "[RECV] @0 [ActionConnectionInfo] SessionId:s BuildId:0.74.16|Atlantis ServerIP:0 CardDatabaseVersion:c\n",
        "[RECV] @0 [ActionCreateCard] BlackCat<%s> Me<U>:Shop[2] 1/1 Cost:2 Flags:+M\n",
        "[RECV] @0 [ActionAddPlayer] not a card action\n",
        "[RECV] @0 [ActionPlayFX] FX_SHOPROLL_ENTER_01 BlackCat<%s> --> BlackCat<%s>\n",
        "[RECV] @0 [ActionCreateCard] FreeRoll<%s> Me<U>:Spell[0]  Cost:0\n",
        "[RECV] @0 [ActionCastSpell] FreeRoll<%s> --> NONE<00000000>\n",
        "[RECV] @0 [ActionDeath] BlackCat<%s>\n",
    ]

    def setUp(self):
        self.cat, self.roll = guid(), guid()
        cat, roll = record_actions.card_uid(self.cat), record_actions.card_uid(self.roll)
        self.log = [self.LOG[0], self.LOG[1] % cat, self.LOG[2], self.LOG[3] % (cat, cat), self.LOG[4] % roll,
                    self.LOG[5] % roll, self.LOG[6] % cat]
        self.events = decode(create(self.cat, 100, "Shop", slot=2) + fx("FX_SHOPROLL_ENTER_01", self.cat, [self.cat])
                             + create(self.roll, 200, "Spell") + cast(self.roll) + death(self.cat))

    def test_card_uid_is_the_logs(self):
        self.assertEqual(record_actions.card_uid(bytes.fromhex("756536f1") + bytes(12)),
                         "f1366575")

    def test_log_games_split_at_connection_info(self):
        cat, roll = record_actions.card_uid(self.cat), record_actions.card_uid(self.roll)
        games = record_actions.log_games(self.log + self.log)
        self.assertEqual(len(games), 2)
        self.assertEqual([a[:2] for a in games[0]], [
            ("ActionCreateCard", cat), ("ActionPlayFX", cat), ("ActionCreateCard", roll), ("ActionCastSpell", roll),
            ("ActionDeath", cat)])

    def test_agreeing_record_has_no_differences(self):
        self.assertEqual(record_actions.compare(self.events, record_actions.log_games(self.log)[0]), [])

    def test_differences_name_both_sides(self):
        log_without_death = record_actions.log_games(self.log[:-1])[0]
        self.assertEqual(record_actions.compare(self.events, log_without_death),
                         ["record only: record @%d ActionDeath<%s>" % (self.events[-1].offset,
                                                                       record_actions.card_uid(self.cat))])
        missing = record_actions.compare(self.events[:1], record_actions.log_games(self.log)[0])
        self.assertEqual(len(missing), 4)
        self.assertTrue(all(line.startswith("log only:") for line in missing))


if __name__ == "__main__":
    unittest.main()
