"""
Replays the committed, anonymized game logs in tests/fixtures/logs through the parser and compares what comes out
with the expected summary next to each log. Unlike test_log_replay, this runs anywhere (CI included).

After a deliberate parser change, regenerate the expected files and review the diff:
    set UPDATE_FIXTURES=1 && venv\\Scripts\\python -m unittest tests.test_fixture_logs
New logs: tools/make_fixture_log.py.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path

from sbbtracker import sim_input
from sbbtracker.parsers import log_parser

FIXTURES = Path(__file__).parent.joinpath("fixtures", "logs")
LOGS = sorted(FIXTURES.glob("*.log.gz"))


def unpack(path: Path) -> Path:
    out = Path(tempfile.mkdtemp()).joinpath("Player.log")
    out.write_bytes(gzip.decompress(path.read_bytes()))
    return out


def summarize(updates) -> list:
    """What the tracker learns from a log, game by game, in a form that is stable and readable in a diff."""
    games = []
    game = None
    for update in updates:
        job, state = update.job, update.state
        if job == log_parser.JOB_MATCHMAKING:
            pending_queue = getattr(state, "queue", None)
        elif job == log_parser.JOB_NEWGAME:
            game = {"game-id": state.session_id, "queue": locals().get("pending_queue"), "fights": [],
                    "heroes-offered": None, "result": None}
            games.append(game)
        elif game is None:
            continue
        elif job == log_parser.JOB_HERODISCOVER:
            game["heroes-offered"] = state.choices
        elif job == log_parser.JOB_ROUNDINFO:
            game["round"] = state.round_num
        elif job == log_parser.JOB_BOARDINFO:
            sim = sim_input.to_sim_input(state)
            game["fights"].append({
                "round": game.get("round", 0),
                "boards": {player: {"hero": data["hero"], "level": data["level"],
                                    "characters": [f"{c['position']}:{c['id']} {c['attack']}/{c['health']}"
                                                   f"{' G' if c['golden'] else ''}" for c in data["characters"]],
                                    "treasures": data["treasures"], "spells": data["spells"],
                                    "hand": [c["id"] for c in data["hand"]]}
                           for player, data in sorted(sim.items())},
            })
        elif job == log_parser.JOB_FIGHTRESULT and game["fights"]:
            game["fights"][-1]["result"] = ("draw" if state.draw else "win" if state.won else
                                            "loss" if state.lost else None)
            game["fights"][-1]["damage"] = state.damage
        elif job == log_parser.JOB_ENDGAME:
            game["result"] = {"place": state.place, "placement-logged": state.placement_logged,
                              "mmr": state.mmr, "hero": state.heroid}
        game.pop("round", None) if job == log_parser.JOB_ENDGAME else None
    return games


class FixtureLogTest(unittest.TestCase):
    def test_fixture_logs_parse_as_expected(self):
        self.assertTrue(LOGS, "no fixture logs")
        for path in LOGS:
            with self.subTest(log=path.name):
                summary = summarize(log_parser.replay(unpack(path)))
                expected_path = path.with_name(path.name.replace(".log.gz", ".expected.json"))
                if os.environ.get("UPDATE_FIXTURES") or not expected_path.exists():
                    expected_path.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
                expected = json.loads(expected_path.read_text(encoding="utf-8"))
                self.assertEqual(json.loads(json.dumps(summary)), expected)

    def test_every_fight_has_two_boards_with_heroes_levels_and_a_result(self):
        for path in LOGS:
            with self.subTest(log=path.name):
                for game in summarize(log_parser.replay(unpack(path))):
                    self.assertTrue(game["fights"])
                    self.assertIsNotNone(game["result"])
                    for fight in game["fights"]:
                        self.assertEqual(len(fight["boards"]), 2)
                        self.assertIn(fight.get("result"), ("win", "loss", "draw"))
                        for board in fight["boards"].values():
                            self.assertTrue(board["hero"].startswith("SBB_HERO_"), board["hero"])
                            self.assertGreater(board["level"], 0)
                            for character in board["characters"]:
                                # card ids, not the log's names (SBB_, or SPK_ for some: Empress Pea)
                                self.assertRegex(character, r":(SBB|SPK)_CHARACTER_")

    def test_fixtures_hold_no_personal_data(self):
        for path in LOGS:
            with self.subTest(log=path.name):
                text = gzip.decompress(path.read_bytes()).decode("utf-8")
                self.assertNotIn("Session Ticket", text)
                self.assertNotIn("PlayFabID", text)
                self.assertIn("ServerIP:0.0.0.0", text)
                names = set(name for name in __import__("re").findall(r"=='(.*?)'==", text))
                self.assertTrue(names <= {"Me"} | {f"Player{i}" for i in range(1, 100)}, names)


if __name__ == "__main__":
    unittest.main()
