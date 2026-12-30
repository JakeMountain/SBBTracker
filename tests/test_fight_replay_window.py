"""
The Fight Replay window (sbbtracker/windows/fight_replay_window.py), its model and board widget, and the .sbbfight
file (sbbtracker/fight_file.py), on the committed fixture log. Everything runs offscreen.
"""
import tests  # noqa: F401  (isolates APPDATA first)
from tests import planted_bug

import gc
import gzip
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from sbbtracker import fight_file, fight_replay as fr, fight_share, settings
from sbbtracker.windows import fight_replay_window as frw
from sbbtracker.windows.fight_replay_model import EMPTY, FAILED, FightReplayModel, READY, VIEW_REAL, VIEW_SIDE
from sbbtracker.windows.replay_board import DIFFERENT, ReplayBoard, art_path

FIXTURE = Path(__file__).parent.joinpath('fixtures', 'logs', 'ranked-2games.log.gz')
SNAPSHOT = Path(__file__).parent.joinpath('fixtures', 'replay-board-fight21-step8.png')
TEXT = fr.read_log_text(FIXTURE)
_LINES = TEXT.splitlines(keepends=True)
_SECOND = [i for i, line in enumerate(_LINES) if '[ActionConnectionInfo]' in line][1]
GAME_1 = ''.join(_LINES[:_SECOND - 1])  # (the first game: what Match History opens)
DIVERGING, CLEAN = 21, 23  # (a fight of the fixture that parts ways, the planted bug's, and one that doesn't)
HAVE_ART = Path(art_path('SBB_CHARACTER_MEDUSA')).exists()

app = QApplication.instance() or QApplication([])


def real_names(text: str) -> str:
    """The fixture as a player's own log would be: the opponent has a real name, and the server an address."""
    return text.replace('Player13  <', 'Zorbulax99<').replace("'Player13'", "'Zorbulax99'") \
        .replace('ServerIP:0.0.0.0', 'ServerIP:203.0.113.7')


def loaded_model(first=None) -> FightReplayModel:
    settings.set_(settings.fight_replay_view, '')
    model = FightReplayModel(background=False)
    model.load_text(TEXT, game={'title': 'Ranked'}, first=first)
    return model


def setUpModule():
    planted_bug.plant()  # (fight 21 diverges again: see tests/planted_bug.py)


def tearDownModule():
    planted_bug.remove()
    # The models and their loader threads these tests leave behind are freed here, on this (the UI) thread. Left to
    # the garbage collector they were freed whenever it next ran: on CI, while the Units tab's tests had a worker
    # thread running, and the run aborted there (Qt objects freed off their thread). Collecting first fixed it.
    gc.collect()


class ModelTest(unittest.TestCase):
    def test_loading_gives_every_fight_its_status(self):
        model = loaded_model()
        self.assertEqual((model.state, len(model.fights)), (READY, 25))
        statuses = [model.status(i) for i in range(25)]
        # (24 is Romeo's Juliet from before the game changed, TO-045: clean under that rule)
        self.assertEqual([i for i, status in enumerate(statuses) if status == 'diverged'], [DIVERGING])
        self.assertEqual(statuses.count('clean'), 24)

    def test_stepping_stays_in_range(self):
        model = loaded_model(first=DIVERGING)
        self.assertEqual((model.fight_index, model.step, model.n_steps), (DIVERGING, 0, 15))
        model.previous_step()
        self.assertEqual(model.step, 0)
        model.next_step()
        model.next_step()
        self.assertEqual(model.step, 2)
        model.last_step()
        self.assertEqual(model.step, 14)
        self.assertFalse(model.next_step())
        model.first_step()
        self.assertEqual(model.step, 0)
        model.set_step(99)
        self.assertEqual(model.step, 14)

    def test_beat_by_beat_and_attack_by_attack(self):
        model = loaded_model(first=DIVERGING)
        model.set_step(8)
        self.assertEqual((model.step, model.beat), (8, 0))
        visited = []
        while model.step == 8:
            visited.append(model.beat)
            model.next_beat()
        self.assertEqual(visited, [0, 1, 2, 3, 4])  # (side by side: the beats of both sides)
        model.previous_beat()
        self.assertEqual((model.step, model.beat), (8, 4))
        model.previous_step()  # (to this step's attack first)
        self.assertEqual((model.step, model.beat), (8, 0))
        model.previous_step()
        self.assertEqual((model.step, model.beat), (7, 0))
        model.next_step()
        self.assertEqual((model.step, model.beat), (8, 0))
        model.last_step()
        self.assertEqual(model.position, len(model.positions()) - 1)
        self.assertFalse(model.next_beat())

    def test_the_real_view_stops_only_at_the_games_beats(self):
        model = loaded_model(first=DIVERGING)
        model.set_view(VIEW_REAL)
        self.assertEqual([b for s, b in model.positions() if s == 8], [0, 1, 2, 3])  # (not the simulator's own)
        model.set_view(VIEW_SIDE)
        model.set_step(8)
        for _ in range(4):
            model.next_beat()
        self.assertEqual((model.step, model.beat), (8, 4))
        model.set_view(VIEW_REAL)  # (that beat is the simulator's only: back to the game's last)
        self.assertEqual((model.step, model.beat), (8, 3))
        settings.set_(settings.fight_replay_view, '')

    def test_jump_to_the_divergence(self):
        model = loaded_model(first=DIVERGING)
        self.assertTrue(model.jump_to_divergence())
        self.assertEqual((model.step, model.divergence_step), (8, 8))
        self.assertEqual(model.beat, 3)  # (the Shoulder Faeries' buff: the beat where the difference starts)
        model.select_fight(CLEAN)
        self.assertEqual(model.step, 0)  # (another fight starts at its start)
        self.assertFalse(model.jump_to_divergence())
        self.assertIsNone(model.divergence_step)

    def test_view_defaults_follow_the_fight_and_the_choice_is_remembered(self):
        model = loaded_model(first=DIVERGING)
        self.assertEqual(model.view_mode, VIEW_SIDE)  # (it parted ways)
        model.select_fight(CLEAN)
        self.assertEqual(model.view_mode, VIEW_REAL)
        model.set_view(VIEW_SIDE)
        self.assertEqual(model.view_mode, VIEW_SIDE)
        model.select_fight(0)
        self.assertEqual(model.view_mode, VIEW_SIDE)  # (the choice now holds for every fight)
        self.assertEqual(settings.get(settings.fight_replay_view), VIEW_SIDE)
        settings.set_(settings.fight_replay_view, '')

    def test_next_and_previous_fight(self):
        model = loaded_model()
        model.set_step(0)
        model.next_fight()
        self.assertEqual(model.fight_index, 1)
        model.previous_fight()
        model.previous_fight()
        self.assertEqual(model.fight_index, 0)
        for _ in range(40):
            model.next_fight()
        self.assertEqual(model.fight_index, 24)

    def test_opening_at_the_last_fight(self):
        self.assertEqual(loaded_model(first=-1).fight_index, 24)

    def test_loading_runs_on_a_thread_and_a_newer_load_cancels_the_older(self):
        settings.set_(settings.fight_replay_view, '')
        model = FightReplayModel(background=True)
        model.load_text(TEXT)
        self.assertEqual(model.state, 'loading')  # (returns at once; the fights come later)
        model.load_text(TEXT, first=3)  # (the first load's results are dropped)
        deadline = time.time() + 60
        while len(model.details) < 25 and time.time() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        model.wait()
        QCoreApplication.processEvents()
        self.assertEqual((model.state, len(model.details), model.fight_index), (READY, 25, 3))

    def test_a_log_with_no_fights_fails_with_a_message(self):
        model = FightReplayModel(background=False)
        model.load_text('[RECV] @0 [ActionUpdateTurnTimer] Enabled:True Sec:0 TimeStamp:0\n')
        self.assertEqual(model.state, FAILED)
        self.assertIn('No fights', model.message)


class BoardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = loaded_model(first=DIVERGING)
        cls.detail = cls.model.detail
        cls.faeries = ('Player13  ', 6, 'SBB_CHARACTER_GOODANDEVILSISTERS')

    def board(self, step, side_by_side=True, sim=False):
        game, simulator = frw.panel_states(self.detail, step, side_by_side)
        board = ReplayBoard()
        board.resize(760, 760)
        board.set_state(simulator if sim else game)
        return board

    @staticmethod
    def has_red_near(board, key):
        image = board.grab().toImage()
        rect = board.tile_at(key)
        for x in range(int(rect.left()) - 8, int(rect.right()) + 8):
            for y in range(int(rect.top()) - 8, int(rect.bottom()) + 8):
                if 0 <= x < image.width() and 0 <= y < image.height():
                    color = image.pixelColor(x, y)
                    if abs(color.red() - DIFFERENT.red()) < 6 and abs(color.green() - DIFFERENT.green()) < 6 \
                            and abs(color.blue() - DIFFERENT.blue()) < 6:
                        return True
        return False

    def test_it_paints_at_the_start_the_divergence_and_the_result(self):
        for step in (0, 8, self.detail.log_steps - 1):  # (the last step the game has)
            for sim in (False, True):
                board = self.board(step, sim=sim)
                image = board.grab().toImage()
                self.assertFalse(image.isNull())
                self.assertEqual(image.size().width(), 760)
                self.assertTrue(board._tiles, (step, sim))  # (characters were drawn, and can be hovered)

    def test_start_boards_show_every_character(self):
        board = self.board(0)
        board.grab()
        alive = [c for chars in self.detail.steps[0].log.board.values() for c in chars if c.alive]
        self.assertEqual(len(board._tiles), len(alive))
        self.assertEqual(len(alive), 13)

    def test_a_difference_is_outlined_in_red_on_both_panels_and_nowhere_else(self):
        for sim in (False, True):
            board = self.board(8, sim=sim)
            self.assertIn(self.faeries, board.state.differences)
            self.assertTrue(self.has_red_near(board, self.faeries))
        self.assertFalse(self.has_red_near(self.board(7, sim=True), ('Player13  ', 6, 'SBB_CHARACTER_WOMBATSINDISGUISE')))  # (before it: nothing differs)
        self.assertFalse(self.has_red_near(self.board(8, side_by_side=False), self.faeries))  # (real view: no outlines)

    def test_the_dead_are_kept_for_the_step_they_die_in_only(self):
        board = self.board(8)
        board.grab()
        died = [c for c in self.detail.steps[8].log.board['Me        '] if not c.alive]
        self.assertTrue(died)
        keys = {key for _, key in board._tiles}
        self.assertIn(('Me        ', 3, 'SBB_CHARACTER_NIANTHESEATERROR'.replace('THE', ',THE')), keys)
        later = self.board(9)
        later.grab()
        self.assertNotIn(('Me        ', 3, 'SBB_CHARACTER_NIAN,THESEATERROR'), {key for _, key in later._tiles})

    def test_tips_name_the_card_and_both_stat_lines(self):
        tip = frw.step_tips(self.detail, 8)[self.faeries]
        self.assertIn('Shoulder Faeries', tip)
        self.assertIn('In the game: 35/14', tip)
        self.assertIn('Simulator: 16/14', tip)

    def test_panels_say_why_there_is_nothing_to_draw(self):
        _, sim = frw.panel_states(self.detail, 14, True)  # (the simulator did two more steps than the game: the other way)
        self.assertEqual(sim.message, '')
        game, _ = frw.panel_states(self.detail, 14, True)
        self.assertIn('no step 14', game.message)

    def test_an_attack_lands_then_shows_its_damage_and_deaths(self):
        board = self.board(8)
        nian = ('Me        ', 3, 'SBB_CHARACTER_NIAN,THESEATERROR')
        self.assertEqual(board.hits(), {nian: 16, ('Player13  ', 6, 'SBB_CHARACTER_WOMBATSINDISGUISE'): 18})
        self.assertFalse(board.state.side.ranged)
        board.set_progress(0.3)  # (before the impact: the attacker lunges, nothing has died yet)
        self.assertEqual(board.reveal(), 0.0)
        self.assertGreater(abs(board.attacker_offset().y()), 40)
        board.set_progress(1.0)  # (at rest: a little forward, everything shown)
        self.assertEqual(board.reveal(), 1.0)
        self.assertLess(abs(board.attacker_offset().y()), 40)
        board.grab()
        self.assertIn(nian, board._drawn)
        effect = self.board(0)
        self.assertIsNone(effect.attack_geometry())  # (the start: no attack drawn)

    def test_a_ranged_attack_is_a_shot_from_where_it_stands(self):
        detail = fr.detail_replay(fr.read_fights_text(TEXT)[8])
        game, sim = frw.panel_states(detail, 2, True, 0)
        self.assertTrue(game.side.ranged and sim.side.ranged)  # (Court Wizard: "Ranged!" in the log, a ranged attacker in the simulator)
        board = ReplayBoard()
        board.set_state(game)
        board.set_progress(1.0)
        self.assertLess(abs(board.attacker_offset().y()), 20)

    @unittest.skipUnless(HAVE_ART, 'the card art is not here (scripts/fetch-card-art.ps1)')
    def test_the_board_looks_as_it_did(self):
        """A pixel snapshot of fight 21 at step 8 (the game's panel), shrunk to 64 x 64 so fonts and anti-aliasing
        don't matter but layout does. After a deliberate change to the drawing: UPDATE_FIXTURES=1."""
        image = self.board(8).grab().toImage().scaled(64, 64, mode=Qt.SmoothTransformation)
        if os.environ.get('UPDATE_FIXTURES') or not SNAPSHOT.exists():
            image.save(str(SNAPSHOT))
        expected = QImage(str(SNAPSHOT))
        self.assertEqual(expected.size(), image.size())
        total = 0
        for x in range(64):
            for y in range(64):
                a, b = QColor(image.pixel(x, y)), QColor(expected.pixel(x, y))
                total += abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue())
        self.assertLess(total / (64 * 64 * 3), 8, 'the board is drawn differently')


class WindowTest(unittest.TestCase):
    def setUp(self):
        settings.set_(settings.fight_replay_view, '')
        self.window = frw.FightReplayWindow(background=False)

    def tearDown(self):
        self.window.close()

    def test_it_starts_empty_and_asks_for_a_log(self):
        self.assertEqual(self.window.pages.currentIndex(), 1)
        self.assertIn('Open a log file', self.window.message_label.text())
        self.assertFalse(self.window.report_button.isEnabled())

    def test_a_missing_game_log_says_so(self):
        self.window.open_game('no-such-game')
        self.assertEqual(self.window.pages.currentIndex(), 1)
        self.assertIn('no longer available', self.window.message_label.text())
        self.assertIn('4.22', self.window.message_label.text())

    def test_it_builds_and_steps_through_a_fight(self):
        w = self.window
        w.open_text(GAME_1, {'title': 'Ranked · Tiger'}, first=9)
        self.assertEqual(w.pages.currentIndex(), 0)
        self.assertEqual(w.fight_list.count(), 12)  # (one game: no header rows)
        self.assertEqual(w.title_label.text(), 'Ranked · Tiger')
        w.open_text(TEXT, {'title': 'Ranked · Tiger'}, first=DIVERGING)
        self.assertIn('Round 10 vs Skip, the Time Skipper', w.fight_label.text())
        self.assertFalse(w.board_sim.isHidden())  # (side by side: it parted ways)
        self.assertTrue(w.banner.isHidden())  # (the banner starts at the step where it differs)
        self.assertIn('step 8', w.note_label.text())
        w.model.next_step()
        self.assertIn('Step 1 of 14', w.step_label.text())
        w.model.jump_to_divergence()
        self.assertFalse(w.banner.isHidden())
        self.assertIn('Shoulder Faeries 35/14', w.banner_label.text())
        self.assertIn('Shoulder Faeries 16/14', w.banner_label.text())
        self.assertEqual(w.model.positions()[w.timeline.divergence], (8, 3))
        self.assertEqual(w.timeline.current, w.timeline.divergence)
        self.assertIn('effect 3/4: Shoulder Faeries', w.step_label.text())
        self.assertGreater(w.game_events.count(), 3)
        w.model.select_fight(CLEAN)
        self.assertTrue(w.banner.isHidden())
        self.assertTrue(w.board_sim.isHidden())  # (real view)

    def test_keyboard_shortcuts_step_and_jump(self):
        from PySide6.QtGui import QShortcut
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        keys = {s.key().toString(): s for s in w.findChildren(QShortcut)}
        self.assertEqual(set(keys), {'Left', 'Right', 'Ctrl+Left', 'Ctrl+Right', 'Home', 'End', 'Space', 'D', 'Up',
                                     'Down', 'Ctrl+C'})
        keys['Ctrl+Right'].activated.emit()
        keys['Ctrl+Right'].activated.emit()
        self.assertEqual(w.model.step, 2)
        keys['Ctrl+Left'].activated.emit()
        self.assertEqual(w.model.step, 1)
        w.model.set_step(8)
        keys['Right'].activated.emit()
        self.assertEqual((w.model.step, w.model.beat), (8, 1))
        keys['Left'].activated.emit()
        self.assertEqual((w.model.step, w.model.beat), (8, 0))
        keys['D'].activated.emit()
        self.assertEqual(w.model.step, 8)
        keys['End'].activated.emit()
        self.assertEqual(w.model.step, 14)
        keys['Home'].activated.emit()
        self.assertEqual(w.model.step, 0)
        keys['Down'].activated.emit()
        self.assertEqual(w.model.fight_index, DIVERGING + 1)
        keys['Up'].activated.emit()
        self.assertEqual(w.model.fight_index, DIVERGING)

    def test_play_steps_on_and_stops_at_the_end(self):
        w = self.window
        w.open_text(TEXT, {}, first=2)  # (seven steps)
        w.toggle_play()
        self.assertTrue(w.playing)
        self.assertEqual(w.timer.interval(), 1000)
        w.speed.setCurrentIndex(3)
        self.assertEqual(w.timer.interval(), 250)
        for _ in range(len(w.model.positions()) + 2):
            w.tick()
        self.assertEqual(w.model.step, w.model.n_steps - 1)
        self.assertFalse(w.playing)

    def test_play_goes_beat_by_beat_and_an_effect_takes_half_the_time(self):
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        w.model.set_step(8)
        w.toggle_play()
        self.assertEqual(w.timer.interval(), 500)  # (next: the Water Wraith's buff, an effect)
        w.model.set_step(7)
        for _ in range(4):
            w.tick()
        self.assertEqual((w.model.step, w.model.beat), (8, 3))
        w.model.set_step(7)
        self.assertEqual(w.interval(), 1000)  # (next: step 8's attack)
        w.stop_play()

    def test_the_events_of_the_beat_shown_stand_out(self):
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        w.model.jump_to_divergence()

        def rows(widget):
            return [(widget.item(i).text(), not widget.item(i).data(frw.OTHER_BEAT)) for i in range(widget.count())]
        game, sim = rows(w.game_events), rows(w.sim_events)
        self.assertIn(('Shoulder Faeries → 35/14', True), game)
        self.assertIn(('Shoulder Faeries → 16/14', True), sim)  # (the simulator's buff, worded like the game's)
        self.assertIn(('Wombats in Disguise attacks Nian, Sea Terror', False), sim)  # (the step's other beats: faded)
        self.assertEqual(sum(shown for _, shown in game), 2)

    def test_the_panels_say_what_each_beat_is(self):
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        w.model.set_step(8)
        w.model.next_beat()
        self.assertEqual(w.board_game.state.caption, 'Water Wraith')
        self.assertIn('nothing here', w.board_sim.state.caption)
        self.assertEqual(w.board_game.state.for_now, set(w.board_game.state.differences))  # (amber: only the order)
        marks = w.timeline.marks
        self.assertTrue(marks[w.timeline.current].for_now and not marks[w.timeline.current].big)
        self.assertIn('only in the game', marks[w.timeline.current].title)

    def test_the_selected_attack_opens_a_column_of_its_effects(self):
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        bar = w.timeline
        self.assertEqual(len(bar.steps), w.model.n_steps)  # (one big dot a step)
        self.assertGreater(bar.height(), bar.ROW_H)  # (room for the longest column, kept while stepping)
        w.model.set_step(8)
        self.assertEqual(bar._open_step, 8)
        column = bar.steps[8]
        self.assertEqual([bar.marks[i].big for i in column], [True, False, False, False, False])
        bar._set_open(1.0)
        bar.resize(800, bar.height())
        top = bar.point_of(column[-1])
        self.assertLess(top.y(), bar.point_of(column[0]).y())  # (the effects go up from the attack)
        self.assertEqual(bar.index_at(top.x(), top.y()), column[-1])  # (click one: go to it)
        self.assertEqual(bar.index_at(bar.x_of_step(3), bar.base_y()), bar.steps[3][0])  # (another step: its attack)
        self.assertIsNone(bar.point_of(bar.steps[7][1]) if len(bar.steps[7]) > 1 else None)  # (closed columns: hidden)

    def test_reduce_motion_turns_the_animation_off(self):
        w = self.window
        w.open_text(TEXT, {}, first=2)
        settings.set_(settings.reduce_motion, False)
        w._animate_next = True
        w.model.next_step()
        self.assertEqual(w.board_game.animation.state(), w.board_game.animation.State.Running)
        settings.set_(settings.reduce_motion, True)
        w._animate_next = True
        w.model.next_step()
        self.assertNotEqual(w.board_game.animation.state(), w.board_game.animation.State.Running)
        self.assertEqual(w.board_game.progress, 1.0)
        settings.set_(settings.reduce_motion, False)

    def test_the_report_dialog_previews_copies_and_keeps_the_note(self):
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        w.model.jump_to_divergence()
        dialog = frw.ReportDialog(w)
        dialog.note.setPlainText('Faeries should be 35/14')
        self.assertIn('What looks wrong: Faeries should be 35/14', dialog.preview.toPlainText())
        dialog.copy()
        copied = QApplication.clipboard().text()
        self.assertEqual(copied, dialog.preview.toPlainText())
        self.assertIn('Step 8 of 14', copied)
        w.copy_report()  # (Ctrl+C: the same report, without a note)
        self.assertNotIn('What looks wrong', QApplication.clipboard().text())

    def test_raw_log_lines_swap_the_games_column(self):
        w = self.window
        w.open_text(TEXT, {}, first=DIVERGING)
        w.model.set_step(8)
        w.raw_box.setChecked(True)
        first = w.game_events.item(0).text()
        self.assertRegex(first, r'^\d+: \[ActionAttack\]')
        w.raw_box.setChecked(False)
        self.assertNotIn('[Action', w.game_events.item(0).text())

    def test_an_unreadable_shared_fight_says_why(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'x.sbbfight')
            path.write_bytes(b'not a fight')
            self.window.open_path(path)
        self.assertEqual(self.window.pages.currentIndex(), 1)
        self.assertIn("isn't a shared fight", self.window.message_label.text())

    def test_a_shared_fight_opens_in_real_view_and_reruns_locally(self):
        fight = fr.read_fights_text(TEXT)[DIVERGING]
        shared = fight_file.read(fight_file.build(fight, title='Faeries', note='look at step 8'))
        w = self.window
        w.model.load_shared(shared)
        self.assertEqual(w.model.view_mode, VIEW_REAL)
        self.assertEqual(w.fight_list.count(), 1)
        self.assertIn('Faeries', w.title_label.text())
        self.assertIn('look at step 8', w.title_label.text())
        self.assertFalse(w.rerun_button.isHidden())
        w.rerun_button.click()  # (replayed with this tracker's simulator: the steps are its own now)
        self.assertEqual(w.model.detail.replay.divergence.step, 8)
        self.assertEqual(w.model.view_mode, VIEW_SIDE)

    def test_a_log_of_several_games_is_grouped_by_game(self):
        w = self.window
        w.open_text(TEXT, {'title': 'Player.log'}, first=DIVERGING)
        self.assertEqual(w.fight_list.count(), 25 + 2)  # (a header row for each game)
        headers = [w.fight_list.itemWidget(w.fight_list.item(r)).text() for r in (0, 13)]
        self.assertEqual(headers, ['Game 1 · Ranked · Celestial Tiger → Celestial Tiger · 7th',
                                   'Game 2 · Ranked · Celestial Tiger → Celestial Tiger · 5th'])
        self.assertEqual(w.row_of[0], 1)
        self.assertEqual(w.row_of[12], 14)  # (the second game's first fight, after its header)
        self.assertEqual(w.fight_list.currentRow(), w.row_of[DIVERGING])
        self.assertEqual(w.title_label.text(), headers[1])  # (the title bar: the selected fight's game)
        w.model.select_fight(3)
        self.assertEqual(w.title_label.text(), headers[0])
        w.fight_list.setCurrentRow(0)  # (a header can't be selected)
        self.assertEqual(w.model.fight_index, 3)
        w.fight_list.setCurrentRow(w.row_of[12])
        self.assertEqual(w.model.fight_index, 12)
        self.assertEqual(w.title_label.text(), headers[1])

    def test_matching_events_read_the_same_on_both_sides(self):
        model = loaded_model(first=DIVERGING)
        log, sim = frw.happened(model.detail, 8)
        self.assertEqual(log[0][0], sim[0][0])
        self.assertEqual(sim[0][0], 'Wombats in Disguise attacks Nian, Sea Terror')
        self.assertNotIn('slot', ' '.join(t for t, _ in sim))
        self.assertIn(('Shoulder Faeries appears', True), sim)  # (the differing card's line stands out)
        # a name both players have says whose it is, on both sides
        detail = fr.detail_replay(model.fights[1])
        lines = [t for step in range(len(detail.steps)) for side in frw.happened(detail, step) for t, _ in side]
        self.assertTrue(any('(you)' in t for t in lines) and any('(opponent)' in t for t in lines))
        # while the copied report keeps the slots
        self.assertIn('Opponent slot 6 Wombats in Disguise attacks Me slot 3', fight_share.report_text(model.detail, 8))
        self.assertIn('  4. - | Water Wraith\n', fight_share.report_text(model.detail, 8))  # (and the step's beats)

    def test_the_fight_list_marks_each_fight(self):
        w = self.window
        w.open_text(TEXT, {}, first=0)
        self.assertEqual(w.rows[DIVERGING].mark.text(), '◆')
        self.assertEqual(w.rows[CLEAN].mark.text(), '●')
        self.assertIn('step 8', w.rows[DIVERGING].toolTip())


class EntryPointsTest(unittest.TestCase):
    """How the main window opens the replay (with fakes: building the whole main window is for test_session_health)."""

    def fake_window(self, replay_window, rows):
        import pandas as pd
        from types import SimpleNamespace
        from sbbtracker.windows import main_windows as mw
        fake = SimpleNamespace(player_stats=SimpleNamespace(df=pd.DataFrame(rows)), replay_window=lambda: replay_window)
        fake.open_replay_game = lambda game, fight_no=None: mw.SBBTracker.open_replay_game(fake, game, fight_no)
        return fake, mw

    def test_a_fight_double_clicked_on_the_luck_tab_opens_at_that_game_and_fight(self):
        from unittest import mock
        window = frw.FightReplayWindow(background=False)
        self.addCleanup(window.close)
        game_id = 'game-1'
        rows = [{'SessionId': game_id + ' ', 'Mode': 'Ranked', 'Timestamp': '2026-12-08 21:14:00', 'StartingHero': 'Mask',
                 'EndingHero': 'Grandmother', 'Placement': '3'}]
        fake, mw = self.fake_window(window, rows)
        with mock.patch('sbbtracker.game_logs.find_game_log', return_value=GAME_1) as find:
            mw.SBBTracker.open_replay_fight(fake, game_id, 5)
        find.assert_called_once_with(game_id)
        self.assertEqual(window.model.fight_index, 5)  # (fight numbers are 0-based, like the replay's)
        self.assertEqual(window.fight_list.count(), 12)  # (just that game)
        self.assertEqual(window.title_label.text(), 'Ranked · 2026-12-08 21:14 · Mask → Grandmother · 3')

    def test_a_game_that_is_not_in_the_history_still_opens(self):
        from unittest import mock
        window = frw.FightReplayWindow(background=False)
        self.addCleanup(window.close)
        fake, mw = self.fake_window(window, [{'SessionId': 'other'}])
        with mock.patch('sbbtracker.game_logs.find_game_log', return_value=None):
            mw.SBBTracker.open_replay_fight(fake, 'unknown', 0)
        self.assertIn('no longer available', window.message_label.text())

    def test_the_luck_tab_is_connected_to_it(self):
        import inspect
        from sbbtracker.windows import main_windows as mw
        self.assertIn('self.luck_tab.fight_activated.connect(self.open_replay_fight)',
                      inspect.getsource(mw.SBBTracker.__init__))


class FightFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights_text(real_names(TEXT))

    def test_writing_then_reading_returns_the_same_fight(self):
        fight = self.fights[DIVERGING]
        with tempfile.TemporaryDirectory() as folder:
            path = fight_file.write(fight, Path(folder, 'f.sbbfight'), title='Round 10', note='the Faeries', mode='Ranked')
            shared = fight_file.read(path)
        self.assertEqual((shared.title, shared.note, shared.meta['round'], shared.meta['mode']),
                         ('Round 10', 'the Faeries', 10, 'Ranked'))
        self.assertEqual(shared.meta['heroes'], {'Me': 'SBB_HERO_THECOLLECTOR', 'Opponent': 'SBB_HERO_SKIP,THETIMESKIPPER'})
        again = shared.fight
        self.assertEqual((again.round, again.result, again.damage, len(again.steps)),
                         (fight.round, fight.result, fight.damage, len(fight.steps)))
        self.assertEqual([s.attack and s.attack[0][1:] for s in again.steps],
                         [s.attack and s.attack[0][1:] for s in fight.steps])
        # the worked-out steps come with it: the same divergence, without running the simulator
        detail = shared.detail
        self.assertEqual((detail.replay.divergence.step, detail.log_steps, detail.sim_steps), (8, 13, 15))
        fresh = fr.detail_replay(again)
        self.assertEqual(fr.describe_divergence(detail), fr.describe_divergence(fresh))
        self.assertEqual({k: v for k, v in detail.steps[8].differences.items()}, fresh.steps[8].differences)
        self.assertEqual([c.key for chars in detail.steps[8].sim.board.values() for c in chars],
                         [c.key for chars in fresh.steps[8].sim.board.values() for c in chars])
        # and its beats
        self.assertEqual(detail.divergence_beat(), fresh.divergence_beat())
        self.assertEqual([(b.kind, b.log and b.log.caption, b.sim and b.sim.beat, b.differences)
                          for b in detail.beats(8)],
                         [(b.kind, b.log and b.log.caption, b.sim and b.sim.beat, b.differences)
                          for b in fresh.beats(8)])

    def test_a_file_from_before_beats_shows_each_step_as_one(self):
        body = json.loads(gzip.decompress(fight_file.build(self.fights[DIVERGING])))
        for step in body['steps']['steps']:
            step.pop('beats')
        shared = fight_file.read(gzip.compress(json.dumps(body).encode()))
        model = FightReplayModel(background=False)
        model.load_shared(shared)
        self.assertEqual(model.positions(), [(i, 0) for i in range(model.n_steps)])
        self.assertTrue(model.jump_to_divergence())
        self.assertEqual((model.step, model.beat), (8, 0))

    def test_it_holds_nothing_personal(self):
        for index in (DIVERGING, CLEAN):
            raw = gzip.decompress(fight_file.build(self.fights[index], title='t', note='n')).decode('utf-8')
            self.assertNotIn('Zorbulax', raw)
            self.assertNotIn('203.0.113.7', raw)
            self.assertNotIn('Session Ticket', raw)
            self.assertEqual(fight_share.leaks(json.loads(raw)['log']), [])
            self.assertTrue(all(int(account, 16) < 1000 for account in re.findall(r'\b[0-9A-Fa-f]{32}\b', raw)))

    def test_the_name_is_there_only_when_given(self):
        fight = self.fights[CLEAN]
        self.assertEqual(fight_file.read(fight_file.build(fight)).name, '')
        self.assertEqual(fight_file.read(fight_file.build(fight, name='Jake')).name, 'Jake')

    def test_the_size_cap_holds(self):
        sizes = [len(fight_file.build(f)) for f in self.fights]
        self.assertLess(max(sizes), fight_file.MAX_BYTES)
        self.assertGreater(max(sizes), 5000)
        small = sorted(sizes)[len(sizes) // 2]
        original = fight_file.MAX_BYTES
        try:
            fight_file.MAX_BYTES = small  # (only the log and no steps fits, then nothing does)
            with self.assertRaises(fight_file.FightFileError) as caught:
                fight_file.build(self.fights[DIVERGING])
            self.assertIn('too big', str(caught.exception))
        finally:
            fight_file.MAX_BYTES = original
        with self.assertRaises(fight_file.FightFileError):
            fight_file.read(b'x' * (fight_file.MAX_BYTES + 1))

    def test_a_file_without_steps_is_still_opened_and_replayed(self):
        body = json.loads(gzip.decompress(fight_file.build(self.fights[DIVERGING])))
        body.pop('steps')
        body['future-key'] = {'anything': 1}  # (later versions can add to the format)
        shared = fight_file.read(gzip.compress(json.dumps(body).encode()))
        self.assertIsNone(shared.detail)
        model = FightReplayModel(background=False)
        model.load_shared(shared)
        self.assertEqual((model.state, model.status(0), model.divergence_step), (READY, 'diverged', 8))

    def test_files_from_other_versions_open_or_say_why_not(self):
        body = json.loads(gzip.decompress(fight_file.build(self.fights[CLEAN])))

        def packed(**changes):
            return gzip.compress(json.dumps({**body, **changes}).encode())
        with self.assertRaises(fight_file.FightFileError) as newer:
            fight_file.read(packed(format=fight_file.FORMAT + 1))
        self.assertIn('newer SBBTracker', str(newer.exception))
        with self.assertRaises(fight_file.FightFileError) as test_version:
            fight_file.read(packed(format=0))
        self.assertIn('test version', str(test_version.exception))
        with self.assertRaises(fight_file.FightFileError) as no_format:
            fight_file.read(gzip.compress(b'{"log": "x"}'))
        self.assertIn('no format version', str(no_format.exception))
        with self.assertRaises(fight_file.FightFileError):
            fight_file.read(packed(log=''))
        with self.assertRaises(fight_file.FightFileError):
            fight_file.read(gzip.compress(b'not json'))
        # steps from a version that wrote them differently are dropped, and the fight is replayed from its log
        self.assertIsNone(fight_file.read(packed(steps={'players': 1})).detail)
        self.assertIsNotNone(fight_file.read(packed()).detail)

    def test_a_second_launch_hands_the_file_over(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(fight_file.take_open_request(Path(folder)))
            fight_file.request_open(Path('C:/x/y.sbbfight'), Path(folder))
            self.assertEqual(fight_file.take_open_request(Path(folder)), str(Path('C:/x/y.sbbfight')))
            self.assertIsNone(fight_file.take_open_request(Path(folder)))


if __name__ == '__main__':
    unittest.main()
