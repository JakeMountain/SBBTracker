"""What log sharing sends: no login token or account id, and only the asked-for game's part of the log."""
import tests  # noqa: F401  (isolates APPDATA first)

import tempfile
import unittest
from pathlib import Path

from sbbtracker import log_sharing

TICKET = "4a8edc4b5370554e8121a696c84fe59b26d0b6c7a32cc007"  # made up; the same shape as the game's
PLAYFAB = "0123456789ABCDEF"

LOG = f"""Login Success: PlayFabID: {PLAYFAB}
REQUEST MATCHMAKER FOR 8P_RANKED_Atlantis
Session Ticket: {TICKET}
[RECV] @0 [ActionConnectionInfo] SessionId:{TICKET} BuildId:0.74.16|Atlantis ServerIP:192.0.2.1 CardDatabaseVersion:x
[RECV] @0 [ActionEnterShopPhase] first game
[RECV] @0 [ActionEnterResultsPhase] first game over
Session Ticket: {TICKET}
[RECV] @0 [ActionConnectionInfo] SessionId:{TICKET} BuildId:0.74.16|Atlantis ServerIP:192.0.2.1 CardDatabaseVersion:x
[RECV] @0 [ActionEnterShopPhase] second game
"""


class RedactTest(unittest.TestCase):
    def test_no_ticket_or_account_id_is_left(self):
        text = log_sharing.redact(LOG)
        self.assertNotIn(TICKET, text)
        self.assertNotIn(PLAYFAB, text)
        self.assertIn(log_sharing.anonymize(TICKET), text)  # games stay distinguishable

    def test_game_ids_keep_their_number_in_the_launch(self):
        self.assertEqual(log_sharing.anonymize_game_id(f"{TICKET}-2"), log_sharing.anonymize(TICKET) + "-2")
        self.assertEqual(log_sharing.anonymize_game_id(TICKET), log_sharing.anonymize(TICKET))


class GameLogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.log = Path(folder).joinpath("Player.log")
        self.log.write_text(LOG, encoding="utf-8")

    def test_each_game_gets_only_its_own_lines(self):
        first = log_sharing.game_log(TICKET, self.log)
        second = log_sharing.game_log(f"{TICKET}-1", self.log)
        self.assertIn("first game over", first)
        self.assertNotIn("second game", first)
        self.assertIn("second game", second)
        self.assertNotIn("first game", second)

    def test_a_game_log_is_redacted_and_starts_after_the_login(self):
        for game_id in (TICKET, f"{TICKET}-1"):
            text = log_sharing.game_log(game_id, self.log)
            self.assertNotIn(TICKET, text)
            self.assertNotIn(PLAYFAB, text)
            self.assertNotIn("Login Success", text)

    def test_a_game_not_in_the_log_gives_nothing(self):
        self.assertEqual(log_sharing.game_log(f"{TICKET}-5", self.log), "")

    def test_the_match_summary_drops_the_display_name(self):
        summary = log_sharing.match_summary({"display-name": "Someone", "match-id": f"{TICKET}-1"})
        self.assertNotIn("display-name", summary)
        self.assertEqual(summary["match-id"], log_sharing.anonymize(TICKET) + "-1")


PLAYERS_LOG = f"""[RECV] @0 [ActionConnectionInfo] SessionId:{TICKET} BuildId:0.74.16|Atlantis ServerIP:192.0.2.1 CardDatabaseVersion:x
[RECV] @0 [ActionAddPlayer] Mountain23<U>=='Mountain2360'==D24E905DA907D6D2DEF82B1E40ED2B82 Health:40 Level:2 Place:1 TheFates<2bd163ae>
[RECV] @0 [ActionAddPlayer] Ikarus2357<x>=='Ikarus2357'==59C4075C1ECC84CE04E6088EF48B8339 Health:40 Level:2 Place:1 Goldilocks<e77a41cc>
[RECV] @0 [ActionAddPlayer] Bob Smith <x>=='Bob Smith'==bot-3 Health:40 Level:2 Place:1 Gwen<62d1e361>
[RECV] @0 [ActionBrawlComplete] Ikarus2357<x> --> 3 --> Mountain23<U>
Someone said Ikarus2357 in a line that isn't an event
"""


class AnonymizeTest(unittest.TestCase):
    def setUp(self):
        self.log = Path(tempfile.mkdtemp()).joinpath("Player.log")
        self.log.write_text(PLAYERS_LOG, encoding="utf-8")
        self.match = {"display-name": "Mountain2360", "match-id": TICKET, "player-id": "Mountain23",
                      "combat-info": [{"Mountain23": {"hero": "x"}, "Ikarus2357": {"hero": "y"}, "round": 1,
                                       "sim-results": {"win-percent": 50}}],
                      "players": [{"player-id": "Mountain23"}, {"player-id": "Ikarus2357"}]}

    def test_a_shared_game_names_nobody(self):
        summary, text = log_sharing.anonymized_game(self.match, TICKET, self.log)
        for secret in ("Mountain23", "Ikarus2357", "D24E905DA907D6D2DEF82B1E40ED2B82",
                       "59C4075C1ECC84CE04E6088EF48B8339", "192.0.2.1", TICKET, "Bob Smith"):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, str(summary))
        self.assertIn("bot-3", text)  # bots stay recognisable: that's how practice games are told apart
        self.assertIn("Me        <U>=='Me'==", text)

    def test_the_log_and_the_match_use_the_same_pseudonyms(self):
        summary, text = log_sharing.anonymized_game(self.match, TICKET, self.log)
        combat = summary["combat-info"][0]
        self.assertEqual(summary["player-id"], "Me        ")
        self.assertIn("Player1   ", combat)  # Ikarus2357, as in the log
        self.assertIn("Player1   <x> --> 3 --> Me        <U>", text)
        self.assertEqual(combat["sim-results"], {"win-percent": 50})  # not a player: kept as it was
        self.assertEqual([p["player-id"] for p in summary["players"]], ["Me        ", "Player1   "])

    def test_the_parser_still_reads_an_anonymized_log(self):
        from sbbtracker.parsers import log_parser
        out = Path(tempfile.mkdtemp()).joinpath("Player.log")
        out.write_text(log_sharing.anonymized_game(self.match, TICKET, self.log)[1], encoding="utf-8")
        jobs = log_parser.replay(out)
        players = [job.state for job in jobs if job.job == log_parser.JOB_PLAYERINFO]
        self.assertEqual([(p.playerid, p.displayname, p.current_player) for p in players],
                         [("Me        ", "Me", True), ("Player1   ", "Player1", False),
                          ("Player2   ", "Player2", False)])
        self.assertEqual(players[2].glg_id, "bot-3")
        result = [job.state for job in jobs if job.job == log_parser.JOB_FIGHTRESULT][0]
        self.assertEqual((result.winner, result.loser, result.damage, result.lost), ("Player1   ", "Me        ", 3, True))

    def test_a_player_named_after_a_card_keeps_the_card(self):
        # A player called "Geppetto" must not rename the hero Geppetto<38052887> (that lost the hero in fixtures),
        # but their own name elsewhere still goes.
        from sbbtracker.anonymize import Anonymizer
        a = Anonymizer()
        out = a.text("[RECV] @0 [ActionAddPlayer] Geppetto   <x>=='Geppetto'==" + "A" * 32 + " Level:2 Geppetto<38052887>\n"
                     "[RECV] @0 [ActionAddPlayer] Mountain23<U>=='Mountain2360'==" + "B" * 32 + " Level:2 Geppetto<38052887>\n"
                     "Mountain2360 left Geppetto and Geppettos\n")
        self.assertEqual(out.count("Geppetto<38052887>"), 2)
        self.assertNotIn("Mountain23", out)
        self.assertIn("Me left Player1 and Geppettos", out)


if __name__ == "__main__":
    unittest.main()
