import logging
import re
from datetime import date

import PySide6
from PySide6.QtCore import QStandardPaths, QThread, Signal
from PySide6.QtGui import QIcon, QIntValidator, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, \
    QFileDialog, QMessageBox, QProgressDialog, QPushButton, QScrollArea, \
    QSlider, \
    QTabWidget, \
    QVBoxLayout, \
    QWidget

from sbbtracker import graphs, languages, log_sharing, match_backup, paths, record_import, settings, stats, version
from sbbtracker.branding import APP_TITLE
from sbbtracker.languages import tr
from sbbtracker.utils.qt_utils import FitComboBox
from sbbtracker.utils import asset_utils, hotkey
from sbbtracker.windows.constants import primary_color

MAX_SIMULATIONS = 100_000  # (a second or so at most)


class ImportThread(QThread):
    """Reads the game's record files (record_import.find_games). The games are added to the history by whoever
    takes `found`, on the UI thread, so a game the log reader records meanwhile can't be added twice."""
    update_progress = Signal(int, int)
    found = Signal(object)
    all_read = Signal(object)  # every record file, for working out whose the matches in the history are

    def __init__(self, everything=False, identify=False):
        super(ImportThread, self).__init__()
        self.everything = everything  # every record file, not only the ones not dealt with yet
        self.identify = identify  # send all_read too

    def run(self):
        try:
            # At start-up the log reader may still be catching up on the game's current launch: leave it those.
            # (Reimport is pressed later, when it has, and anything it recorded is recognized as a duplicate.)
            current = None if self.everything else record_import.current_launch_session()
            games = record_import.find_games(everything=self.everything, progress=self.update_progress.emit,
                                             current_session=current)
        except Exception:
            logging.exception("Couldn't read the game's record files")
            games = []
        self.found.emit(games)
        if self.identify:
            try:
                self.all_read.emit(games if self.everything else record_import.read_all())
            except Exception:
                logging.exception("Couldn't read the record files for the accounts")


class SendLogsThread(QThread):
    done = Signal(str, str)  # reference, error

    def run(self):
        try:
            self.done.emit(log_sharing.send_bundle(), "")
        except Exception as e:
            logging.exception("Couldn't send logs")
            self.done.emit("", str(e))


class NoScrollSlider(QSlider):
    def __init__(self, *args):
        super().__init__(*args)

    def wheelEvent(self, e:PySide6.QtGui.QWheelEvent):
        pass


SIM_SCALE_MIN, SIM_SCALE_MAX = 50, 250


class SliderCombo(QWidget):
    def __init__(self, minimum, maximum, default, step=1):
        super().__init__()
        slider_editor = QHBoxLayout(self)
        self.slider = NoScrollSlider(Qt.Horizontal)
        self.editor = QLineEdit()
        self.slider.setMaximum(maximum)
        self.slider.setMinimum(minimum)
        self.slider.setValue(default)
        self.slider.setSingleStep(step)
        self.slider.setTickInterval(step)
        self.slider.setMinimumWidth(100)
        self.slider.valueChanged.connect(lambda val: self.editor.setText(str(val)))
        self.editor.setValidator(QIntValidator(0, maximum))
        self.editor.setText(str(default))
        self.editor.textEdited.connect(
            lambda text: self.slider.setValue(int(text)) if text != '' else None)
        self.editor.setMinimumWidth(100)
        slider_editor.addWidget(self.slider)
        slider_editor.addWidget(self.editor)

    def get_value(self):
        return int(self.editor.text()) if self.editor.text() else 0

    def set_value(self, value):
        """Show `value` without reporting a change."""
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self.editor.setText(str(value))


class HexColorEdit(QWidget):
    def __init__(self, default):
        super().__init__()
        layout = QHBoxLayout(self)
        self.editor = QLineEdit()
        color_box = QWidget()
        color_box.setMinimumSize(40, 40)
        layout.addWidget(self.editor)
        layout.addWidget(color_box)

        self.editor.textChanged.connect(lambda text: self.update_color(text, color_box))
        self.editor.setText(default)

    def update_color(self, text: str, widget: QWidget):
        valid_hex_color = re.search(r'^#(?:[0-9a-fA-F]{3}){1,2}$', text)

        if valid_hex_color:
            widget.setStyleSheet(f"background-color: {text} ;")


class SettingsCheckbox(QCheckBox):
    def __init__(self, setting: settings.Setting):
        super().__init__()
        self.setting = setting
        self.setChecked(bool(settings.get(setting)))
        # Set to what the box shows, not toggled: a setting changed elsewhere after this was built (the first-run
        # "share your game logs?" question) left the box showing the opposite, and ticking it then turned the
        # setting off.
        self.stateChanged.connect(lambda: settings.set_(setting, self.isChecked()))

    def showEvent(self, event):
        self.setChecked(bool(settings.get(self.setting)))  # show what the setting is now
        super().showEvent(event)


class SettingSection(QFrame):
    def __init__(self, title: str):
        super().__init__()
        internal_layout = QVBoxLayout(self)
        internal_layout.addWidget(QLabel(title), alignment=Qt.AlignTop | Qt.AlignHCenter)
        self.layout = QFormLayout(self)
        internal_layout.addLayout(self.layout)
        self.setObjectName("SettingSection")
        self.setStyleSheet("#SettingSection { border: 2px solid white; }")

    def addRow(self, *args):
        self.layout.addRow(*args)


class SettingsWindow(QMainWindow):
    def __init__(self, main_window):
        super().__init__()
        self.hide()
        self.setWindowModality(Qt.ApplicationModal)
        self.main_window = main_window
        main_widget = QFrame()
        main_layout = QVBoxLayout(main_widget)
        general_settings = QWidget()
        overlay_settings = QWidget()
        overlay_settings_scroll = QScrollArea(widgetResizable=True)
        overlay_settings_scroll.setWidget(overlay_settings)
        about_tab = QWidget()
        data_tab = QWidget()
        advanced_tab = QWidget()
        streaming_tab = QWidget()
        settings_tabs = QTabWidget()
        settings_tabs.addTab(general_settings, tr("General"))
        settings_tabs.addTab(data_tab, tr("Data"))
        settings_tabs.addTab(overlay_settings_scroll, tr("Overlay"))
        settings_tabs.addTab(advanced_tab, tr("Advanced"))
        settings_tabs.addTab(streaming_tab, tr("Streaming"))
        settings_tabs.addTab(about_tab, tr("About"))

        self.setWindowIcon(QIcon(asset_utils.get_asset("icon.png")))
        self.setWindowTitle("SBBTracker settings")

        about_layout = QVBoxLayout(about_tab)
        about_layout.addWidget(QLabel(f"""{APP_TITLE} v{version.__version__}
A community fork for the revived Storybook Brawl.
Original SBBTracker by raschy.


SBBBattleSim by:
reggles44
isik
fredyybob


Special thanks to:
NoLucksGiven,
Asado,
HamiO,
chickenArise,
bnor,
and Lunco
"""))
        about_layout.addStretch()

        general_layout = QFormLayout(general_settings)

        language_select = FitComboBox()
        language_select.addItems(languages.available_languages.keys())
        self.language_select = language_select
        language_select.activated.connect(lambda _: settings.set_(settings.language,
                                                                  languages.available_languages[language_select.currentText()]))

        save_stats_checkbox = SettingsCheckbox(settings.save_stats)

        self.graph_color_chooser = FitComboBox()
        self.graph_color_chooser.addItems(list(graphs.color_palettes.keys()))
        self.graph_color_chooser.setCurrentIndex(max(0, self.graph_color_chooser.findText(
            settings.get(settings.live_palette))))
        self.graph_color_chooser.currentTextChanged.connect(main_window.live_graphs.set_color_palette)

        matchmaking_only_checkbox = SettingsCheckbox(settings.matchmaking_only)
        matchmaking_only_checkbox.setEnabled(save_stats_checkbox.isChecked())

        save_stats_checkbox.stateChanged.connect(lambda state: matchmaking_only_checkbox.setEnabled(bool(state)))

        track_sbb99 = SettingsCheckbox(settings.track_sbb99)
        track_sbb99.setEnabled(save_stats_checkbox.isChecked())

        save_stats_checkbox.stateChanged.connect(lambda state: track_sbb99.setEnabled(bool(state)))

        track_practice = SettingsCheckbox(settings.track_practice)
        track_practice.setEnabled(save_stats_checkbox.isChecked())
        save_stats_checkbox.stateChanged.connect(lambda state: track_practice.setEnabled(bool(state)))

        auto_switch_hero_select_checkbox = SettingsCheckbox(settings.auto_switch_to_hero_select)

        check_for_updates_button = QPushButton(tr("Check for Updates"))
        check_for_updates_button.clicked.connect(main_window.manual_update_check)

        general_layout.addRow(tr("Language"), language_select)
        general_layout.addRow(tr("Save match results"), save_stats_checkbox)
        general_layout.addRow(tr("Save SBB99 Results"), track_sbb99)
        general_layout.addRow(tr("Save practice (bot) games"), track_practice)
        general_layout.addRow(tr("Don't save group lobbies"), matchmaking_only_checkbox)
        general_layout.addRow(tr("Graph color palette"), self.graph_color_chooser)
        general_layout.addRow(tr("Auto Switch to Hero Select"), auto_switch_hero_select_checkbox)
        luck_meter_checkbox = SettingsCheckbox(settings.luck_meter)
        luck_meter_checkbox.setToolTip(tr("How much HP luck saved or cost you against the simulator's odds: a line in the "
                                          "overlay, the Luck tab and a Match History column"))
        luck_meter_checkbox.stateChanged.connect(lambda _: getattr(main_window, "luck_meter_changed", lambda: None)())
        general_layout.addRow(tr("Luck meter"), luck_meter_checkbox)
        general_layout.addRow(tr("Get beta updates (test versions)"), SettingsCheckbox(settings.beta_updates))
        general_layout.addRow(tr("Reduce motion (no animation in the fight replay)"),
                              SettingsCheckbox(settings.reduce_motion))
        general_layout.addRow(check_for_updates_button)

        data_layout = QFormLayout(data_tab)
        export_button = QPushButton(tr("Export Stats"))
        export_button.clicked.connect(main_window.export_csv)
        delete_button = QPushButton(tr("Delete Stats"))
        delete_button.clicked.connect(lambda: main_window.delete_stats(self))
        self.last_backed_up = QLabel(tr("Last backup date") + f":{stats.most_recent_backup_date()}")
        backup_button = QPushButton(tr("Backup Stats"))
        backup_button.clicked.connect(self.backup)
        reimport_button = QPushButton(tr("Reimport Stats"))
        reimport_button.clicked.connect(self.import_stats)

        data_layout.addRow(self.last_backed_up, backup_button)
        data_layout.addWidget(export_button)
        data_layout.addWidget(delete_button)
        data_layout.addWidget(reimport_button)
        open_log_button = QPushButton(tr("Open a log file…"))
        open_log_button.setToolTip(tr("Watch the fights of any Player.log or .log.gz"))
        open_log_button.clicked.connect(lambda: self.open_fights("Logs (*.log *.gz);;All files (*)", "logs"))
        open_shared_button = QPushButton(tr("Open a shared fight…"))
        open_shared_button.clicked.connect(lambda: self.open_fights("Shared fight (*.sbbfight);;All files (*)",
                                                                    "downloads"))
        data_layout.addWidget(open_log_button)
        data_layout.addWidget(open_shared_button)

        sharing_section = SettingSection(tr("Sharing logs with the developer"))
        share_checkbox = SettingsCheckbox(settings.share_game_logs)
        sharing_section.addRow(tr("Share my game logs after each game"), share_checkbox)
        sharing_note = QLabel(tr("Helps fix bugs and tune the simulator. Your game session ticket is removed first, "
                                 "and player names and account ids are replaced with stand-ins.") +
                              f' <a href="{log_sharing.PRIVACY_URL}">' + tr("Details") + "</a><br>" +
                              tr("Your sharing id (quote it to have your data deleted)") + ": " + log_sharing.client_id())
        sharing_note.setWordWrap(True)
        sharing_note.setOpenExternalLinks(True)
        sharing_note.setTextInteractionFlags(Qt.TextBrowserInteraction)
        sharing_section.addRow(sharing_note)
        self.send_logs_button = QPushButton(tr("Send logs to the developer"))
        self.send_logs_button.clicked.connect(self.send_logs)
        save_logs_button = QPushButton(tr("Save logs for a bug report"))
        save_logs_button.clicked.connect(self.save_logs)
        sharing_section.addRow(self.send_logs_button)
        sharing_section.addRow(save_logs_button)
        data_layout.addRow(sharing_section)

        overlay_layout = QVBoxLayout(overlay_settings)

        # General Overlay
        general_overlay_section = SettingSection(tr("General"))

        hide_overlay_in_bg_checkbox = SettingsCheckbox(settings.hide_overlay_in_bg)

        enable_overlay_checkbox = SettingsCheckbox(settings.enable_overlay)
        enable_overlay_checkbox.stateChanged.connect(lambda state: hide_overlay_in_bg_checkbox.setEnabled(bool(state)))

        show_tracker_button_checkbox = SettingsCheckbox(settings.show_tracker_button)
        show_tracker_button_checkbox.setEnabled(enable_overlay_checkbox.isChecked())
        enable_overlay_checkbox.stateChanged.connect(lambda state: show_tracker_button_checkbox.setEnabled(bool(state)))

        show_hero_stats_checkbox = SettingsCheckbox(settings.enable_hero_stats)
        show_hero_stats_checkbox.setEnabled(enable_overlay_checkbox.isChecked())
        enable_overlay_checkbox.stateChanged.connect(lambda state: show_hero_stats_checkbox.setEnabled(bool(state)))

        windows_scaling = SettingsCheckbox(settings.disable_scaling)
        windows_scaling.setEnabled(enable_overlay_checkbox.isChecked())
        enable_overlay_checkbox.stateChanged.connect(lambda state: windows_scaling.setEnabled(bool(state)))

        general_overlay_section.addRow(tr("Enable overlay"), enable_overlay_checkbox)
        general_overlay_section.addRow(tr("Hide if SBB in background (restart to take effect)"), hide_overlay_in_bg_checkbox)
        general_overlay_section.addRow(tr("Enable 'Show Tracker' button"), show_tracker_button_checkbox)
        general_overlay_section.addRow(tr("Enable Hero Selection overlay"), show_hero_stats_checkbox)
        general_overlay_section.addRow(tr("Lock overlay position (no accidental dragging)"),
                                       SettingsCheckbox(settings.lock_overlay))
        general_overlay_section.addRow(QLabel(tr("Press") + f" {hotkey.OVERLAY_HOTKEY_TEXT} " +
                                              tr("to hide or show the overlay")))
        general_overlay_section.addRow(tr("Ignore windows scaling (Windows 8 compatability)"), windows_scaling)
        overlay_layout.addWidget(general_overlay_section)
        # Simulator
        simulator_section = SettingSection(tr("Simulator"))
        enable_sim_checkbox = SettingsCheckbox(settings.enable_sim)
        enable_sim_checkbox.setEnabled(enable_overlay_checkbox.isChecked())
        enable_overlay_checkbox.stateChanged.connect(lambda state: enable_sim_checkbox.setEnabled(bool(state)))

        self.num_sims_silder = SliderCombo(100, MAX_SIMULATIONS, settings.get(settings.number_simulations))
        self.num_threads_slider = SliderCombo(1, settings.max_threads(), settings.get(settings.number_threads))
        self.simulator_transparency_slider = SliderCombo(0, 100, settings.get(settings.simulator_transparency))
        self.simulator_scale_slider = SliderCombo(SIM_SCALE_MIN, SIM_SCALE_MAX, settings.get(settings.simulator_scale))
        self.simulator_layout_chooser = FitComboBox()
        for label, value in ((tr("In a row"), "row"), (tr("Stacked (one per line)"), "stacked")):
            self.simulator_layout_chooser.addItem(label, value)
        self.simulator_layout_chooser.setCurrentIndex(
            max(0, self.simulator_layout_chooser.findData(settings.get(settings.simulator_layout))))
        odds_decimals_checkbox = SettingsCheckbox(settings.odds_decimals)
        odds_during_combat_checkbox = SettingsCheckbox(settings.odds_during_combat)
        odds_during_combat_checkbox.setToolTip(tr("Otherwise they show once the fight is over, so they don't spoil it."))
        self.simulator_adv_scale_slider = SliderCombo(SIM_SCALE_MIN, SIM_SCALE_MAX,
                                                      settings.get(settings.simulator_adv_scale))
        enable_comps = SettingsCheckbox(settings.enable_comps)
        enable_comps.setEnabled(enable_overlay_checkbox.isChecked())

        enable_adv_sim_stats_checkbox = SettingsCheckbox(settings.enable_adv_sim_stats)
        enable_adv_sim_stats_checkbox.setEnabled(enable_overlay_checkbox.isChecked())
        enable_overlay_checkbox.stateChanged.connect(lambda state: enable_adv_sim_stats_checkbox.setEnabled(bool(state)))

        simulator_section.addRow(tr("Enable simulator"), enable_sim_checkbox)
        simulator_section.addRow(tr("Number of simulations"), self.num_sims_silder)
        simulator_section.addRow(tr("Number of threads"), self.num_threads_slider)
        simulator_section.addRow(QLabel(tr("More threads = faster simulation but takes more computing power")))
        simulator_section.addRow(tr("Adjust simulator transparency"), self.simulator_transparency_slider)
        simulator_section.addRow(tr("Simulator scale"), self.simulator_scale_slider)
        simulator_section.addRow(tr("Simulator layout"), self.simulator_layout_chooser)
        simulator_section.addRow(tr("Show odds during combat"), odds_during_combat_checkbox)
        simulator_section.addRow(tr("Show decimals (45.67% rather than 46%)"), odds_decimals_checkbox)
        simulator_section.addRow(tr("Advanced Simulator Stats (EXPERIMENTAL)"), enable_adv_sim_stats_checkbox)
        simulator_section.addRow(tr("Advanced Simulator Stats scale"), self.simulator_adv_scale_slider)
        overlay_layout.addWidget(simulator_section)

        # Comps
        comps_section = SettingSection(tr("Board Comps"))
        enable_overlay_checkbox.stateChanged.connect(lambda state: enable_comps.setEnabled(bool(state)))
        self.comp_transparency_slider = SliderCombo(0, 100, settings.get(settings.boardcomp_transparency))
        self.overlay_comps_scaling = SliderCombo(50, 250, settings.get(settings.overlay_comps_scaling))
        comps_section.addRow(tr("Enable board comps"), enable_comps)
        comps_section.addRow(tr("Board comps scaling"), self.overlay_comps_scaling)
        comps_section.addRow(tr("Adjust comps transparency"), self.comp_transparency_slider)
        overlay_layout.addWidget(comps_section)
        # Turn Display
        turn_section = SettingSection(tr("Turn Display"))
        enable_turn_display = SettingsCheckbox(settings.enable_turn_display)
        enable_turn_display.setEnabled(enable_overlay_checkbox.isChecked())
        enable_overlay_checkbox.stateChanged.connect(lambda state: enable_turn_display.setEnabled(bool(state)))

        turn_display_font = QLineEdit()
        turn_display_font.setValidator(QIntValidator(1, 100))
        turn_display_font.setText(str(settings.get(settings.turn_display_font_size)))
        turn_display_font.textChanged.connect(
            lambda text: self.preview(settings.turn_display_font_size, int(text)) if text.isdigit() else None)
        self.turn_display_font = turn_display_font

        self.turn_transparency = SliderCombo(0, 100, settings.get(settings.turn_display_transparency))
        turn_section.addRow(tr("Enable turn display"), enable_turn_display)
        turn_section.addRow(tr("Turn font size"), turn_display_font)
        turn_section.addRow(tr("Turn transparency"), self.turn_transparency)
        overlay_layout.addWidget(turn_section)

        advanced_layout = QFormLayout(advanced_tab)
        enable_export_comp_checkbox = SettingsCheckbox(settings.export_comp_button)
        show_id_mode = SettingsCheckbox(settings.show_ids)
        show_id_window = SettingsCheckbox(settings.show_id_window)
        atw_strict_mode = SettingsCheckbox(settings.atw_strict_mode)

        atw_start_date = QPushButton()
        atw_start_date.clicked.connect(
            lambda: atw_start_date.setText(settings.set_(settings.atw_start_date, date.today().isoformat())))
        self.atw_start_date = atw_start_date

        advanced_layout.addRow(tr("Enable export last comp button"), enable_export_comp_checkbox)
        advanced_layout.addRow(tr("Hide art and show template ids"), show_id_mode)
        advanced_layout.addRow(tr("Enable ID window"), show_id_window)
        advanced_layout.addRow(tr("All Hero Challenge No Dream Mode"), atw_strict_mode)
        advanced_layout.addRow(tr("Reset All Hero Challenge"), atw_start_date)


        streaming_layout = QFormLayout(streaming_tab)
        enable_stream_overlay = SettingsCheckbox(settings.streaming_mode)

        self.stream_overlay_color = HexColorEdit(settings.get(settings.stream_overlay_color))

        streamable_score = SettingsCheckbox(settings.streamable_score_list)

        self.max_scores = QLineEdit()
        self.max_scores.setText(str(settings.get(settings.streamable_score_max_len)))
        self.max_scores.setValidator(QIntValidator(1, 50))

        reset_scores = QPushButton(tr("Reset"))
        reset_scores.clicked.connect(main_window.streamable_scores.reset)

        streaming_layout.addRow(tr("Show capturable score window"), streamable_score)
        streaming_layout.addRow(tr("Number of scores per line"), self.max_scores)
        streaming_layout.addRow(tr("Reset scores"), reset_scores)
        streaming_layout.addRow(QLabel(tr("Chroma-key filter #00FFFF to hide the scores background")))
        streaming_layout.addRow(QLabel(""))
        streaming_layout.addRow(tr("Show capturable overlay window"), enable_stream_overlay)
        streaming_layout.addRow(tr("Background color"), self.stream_overlay_color)
        streaming_layout.addRow(QLabel(tr("Enabling this will add a copy of the overlay behind your other windows.")))
        streaming_wiki_link = QLabel(
            "<a href=\"https://github.com/SBBTracker/SBBTracker/wiki/Streaming-Settings-Guide\" style=\"color: "
            f"{primary_color};\">{tr('Wiki guide here')}</a>")
        streaming_wiki_link.setTextFormat(Qt.RichText)
        streaming_wiki_link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        streaming_wiki_link.setOpenExternalLinks(True)
        streaming_layout.addRow(streaming_wiki_link)

        save_close_layout = QHBoxLayout()
        self.save_button = QPushButton(tr("Save"))
        self.save_button.clicked.connect(self.save)
        close_button = QPushButton(tr("Cancel"))
        close_button.clicked.connect(self.cancel)
        save_close_layout.addStretch()
        save_close_layout.addWidget(self.save_button)
        save_close_layout.addWidget(close_button)

        main_layout.addWidget(settings_tabs)
        main_layout.addLayout(save_close_layout)

        self.setCentralWidget(main_widget)
        self.setMinimumSize(600, 600)

        # The overlay's look changes as these are moved, so it can be judged on the overlay itself; Cancel puts back
        # what was there when the window opened.
        self.before_edit = None
        for setting, control, fix in self.live_sliders():
            control.slider.valueChanged.connect(
                lambda value, setting=setting, fix=fix: self.preview(setting, fix(value) if fix else value))
        self.simulator_layout_chooser.currentIndexChanged.connect(
            lambda _: self.preview(settings.simulator_layout, self.simulator_layout_chooser.currentData()))

    def live_sliders(self):
        def clamp(value):
            return min(max(value, SIM_SCALE_MIN), SIM_SCALE_MAX)
        return [(settings.boardcomp_transparency, self.comp_transparency_slider, None),
                (settings.overlay_comps_scaling, self.overlay_comps_scaling, None),
                (settings.simulator_transparency, self.simulator_transparency_slider, None),
                (settings.simulator_scale, self.simulator_scale_slider, clamp),
                (settings.simulator_adv_scale, self.simulator_adv_scale_slider, clamp),
                (settings.turn_display_transparency, self.turn_transparency, None)]

    def edited_settings(self):
        """Every setting a control here changes as it is used, before Save: what Cancel has to put back. (The other
        controls are only read by save.)"""
        return [setting for setting, _, _ in self.live_sliders()] + \
            [box.setting for box in self.findChildren(SettingsCheckbox)] + \
            [settings.simulator_layout, settings.turn_display_font_size, settings.language, settings.atw_start_date]

    def show_settings(self):
        """Every control showing its setting as it is now: one left as it was at a Cancel would be saved by the next
        Save."""
        for setting, control, _ in self.live_sliders():
            control.set_value(int(settings.get(setting)))
        for box in self.findChildren(SettingsCheckbox):
            box.setChecked(bool(settings.get(box.setting)))
        names = {code: name for name, code in languages.available_languages.items()}
        self.language_select.setCurrentIndex(
            max(0, self.language_select.findText(names.get(settings.get(settings.language), "English"))))
        self.graph_color_chooser.setCurrentIndex(
            max(0, self.graph_color_chooser.findText(settings.get(settings.live_palette))))
        self.num_sims_silder.set_value(int(settings.get(settings.number_simulations)))
        self.num_threads_slider.set_value(int(settings.get(settings.number_threads)))
        self.stream_overlay_color.editor.setText(settings.get(settings.stream_overlay_color))
        self.max_scores.setText(str(settings.get(settings.streamable_score_max_len)))
        self.atw_start_date.setText(str(settings.get(settings.atw_start_date)))
        self.simulator_layout_chooser.blockSignals(True)
        self.simulator_layout_chooser.setCurrentIndex(
            max(0, self.simulator_layout_chooser.findData(settings.get(settings.simulator_layout))))
        self.simulator_layout_chooser.blockSignals(False)
        self.turn_display_font.blockSignals(True)
        self.turn_display_font.setText(str(settings.get(settings.turn_display_font_size)))
        self.turn_display_font.blockSignals(False)

    def showEvent(self, event):
        if self.before_edit is None:  # (not when it comes back from being minimized, half edited)
            self.before_edit = {setting: settings.get(setting) for setting in self.edited_settings()}
            self.show_settings()
        super().showEvent(event)

    def preview(self, setting, value):
        settings.set_(setting, value)
        self.apply_overlay_look()
        if setting in (settings.boardcomp_transparency, settings.overlay_comps_scaling):
            self.main_window.overlay.preview_comp()

    def apply_overlay_look(self):
        for overlay in (self.main_window.overlay, self.main_window.streamer_overlay):
            overlay.update_comp_scaling()
            overlay.set_transparency()

    def cancel(self):
        if self.before_edit is not None:
            for setting, value in self.before_edit.items():
                settings.set_(setting, value)
            self.before_edit = None
            self.show_settings()  # (and what follows a control, such as the graphs' colors, goes back with it)
            self.apply_overlay_look()
        self.hide()

    def closeEvent(self, event):
        self.cancel()  # the window's X is Cancel
        super().closeEvent(event)

    def hideEvent(self, event):
        self.main_window.overlay.end_comp_preview()
        super().hideEvent(event)

    def save(self):
        self.before_edit = None  # kept: nothing for Cancel to put back
        settings.set_(settings.live_palette, self.graph_color_chooser.currentText())
        settings.set_(settings.boardcomp_transparency, self.comp_transparency_slider.get_value())
        settings.set_(settings.simulator_transparency, self.simulator_transparency_slider.get_value())
        settings.set_(settings.simulator_scale,
                      min(max(self.simulator_scale_slider.get_value(), SIM_SCALE_MIN), SIM_SCALE_MAX))
        settings.set_(settings.simulator_layout, self.simulator_layout_chooser.currentData())
        settings.set_(settings.simulator_adv_scale,
                      min(max(self.simulator_adv_scale_slider.get_value(), SIM_SCALE_MIN), SIM_SCALE_MAX))
        # 1 to 4 worker processes. (This was max(value, 4): saving the settings, for any reason, set it to 4.)
        settings.set_(settings.number_threads, min(max(self.num_threads_slider.get_value(), 1), settings.max_threads()))
        settings.set_(settings.number_simulations, min(max(self.num_sims_silder.get_value(), 100), MAX_SIMULATIONS))
        settings.set_(settings.stream_overlay_color, self.stream_overlay_color.editor.text())
        settings.set_(settings.overlay_comps_scaling, self.overlay_comps_scaling.get_value())
        settings.set_(settings.turn_display_transparency, self.turn_transparency.get_value())

        max_scores_val = self.max_scores.text()
        if max_scores_val and int(max_scores_val) > 0:
            settings.set_(settings.streamable_score_max_len, int(max_scores_val))

        settings.save()
        self.hide()

        self.main_window.shop_display.show() if settings.get(settings.show_id_window) else self.main_window.shop_display.hide()
        self.main_window.overlay.update_comp_scaling()
        self.main_window.streamer_overlay.update_comp_scaling()
        self.main_window.overlay.set_transparency()
        self.main_window.show_scores()
        self.main_window.show_overlay()
        if settings.get(settings.streaming_mode):
            self.main_window.streamer_overlay.show()
            self.main_window.streamer_overlay.apply_background()
            self.main_window.streamer_overlay.turn_display.setVisible(settings.get(settings.enable_turn_display))
        else:
            self.main_window.streamer_overlay.hide()
        self.main_window.overlay.set_comps_enabled(settings.get(settings.enable_comps))
        self.main_window.streamer_overlay.set_comps_enabled(settings.get(settings.enable_comps))
        self.main_window.overlay.simulation_stats.setVisible(settings.get(settings.enable_sim))
        if settings.get(settings.odds_during_combat):  # switched on in the middle of a fight: show the odds held back
            self.main_window.overlay_state.show_chances()
        self.main_window.overlay.show_button.setVisible(settings.get(settings.show_tracker_button))
        self.main_window.overlay.turn_display.setVisible(settings.get(settings.enable_turn_display))
        self.main_window.overlay.adv_simulation_stats.setVisible(settings.get(settings.enable_adv_sim_stats))
        self.main_window.export_comp_action.setVisible(settings.get(settings.export_comp_button))
        # practice games show in Match History only while saving them is on
        self.main_window.match_history.page = 1
        self.main_window.match_history.update_history_table()

    def open_fights(self, name_filter: str, start: str):
        path, _ = QFileDialog.getOpenFileName(self, tr("Open…"), paths.start_folder(start), name_filter)
        if path:
            self.main_window.open_fight_file(path)

    def import_stats(self):
        message = tr("The game keeps a record file of every game you play. The tracker adds the games in them that "
                     "aren't in your match history when it starts.\n\nReimport goes through all of them again, "
                     "including games you deleted from the match history. Games already in it aren't added twice. "
                     "Only the results are imported (heroes, placement and MMR), not the boards.\n\nReimport now?")
        reply = QMessageBox.question(self, tr("Reimport Stats?"), message)
        if reply == QMessageBox.Yes:
            self.import_thread = ImportThread(everything=True, identify=True)
            self.progress = QProgressDialog(tr("Import progress"), tr("Cancel"), 0, 100, self)
            self.progress.setWindowTitle(tr("Importer"))
            self.import_thread.update_progress.connect(self.handle_import_progress)
            self.import_thread.found.connect(self.imported)
            self.import_thread.all_read.connect(self.main_window.fill_in_accounts)
            # (Cancel only hides the dialog: the thread just reads files, and stopping it part way gains nothing)
            self.import_thread.start()
            self.progress.show()

    def imported(self, found):
        self.progress.close()
        added = self.main_window.add_imported_games(found)
        QMessageBox.information(self, tr("Importer"), tr("Games added to the match history") + f": {len(added)}")

    def send_logs(self):
        reply = QMessageBox.question(self, tr("Send logs to the developer"),
                                     tr("Send your current game and tracker logs to the SBBTracker developer?") +
                                     "\n\n" + tr("Your game session ticket is removed first. The logs include the names "
                                                 "of players in your recent lobbies."))
        if reply != QMessageBox.Yes:
            return
        self.send_logs_button.setEnabled(False)
        self.send_logs_button.setText(tr("Sending..."))
        self.send_logs_thread = SendLogsThread()
        self.send_logs_thread.done.connect(self.logs_sent)
        self.send_logs_thread.start()

    def logs_sent(self, reference, error):
        self.send_logs_button.setEnabled(True)
        self.send_logs_button.setText(tr("Send logs to the developer"))
        if error:
            QMessageBox.warning(self, tr("Send logs to the developer"),
                                tr("Couldn't send the logs") + f":\n{error}\n\n" +
                                tr("You can use 'Save logs for a bug report' and attach the zip to a GitHub "
                                   "issue instead."))
        else:
            QMessageBox.information(self, tr("Send logs to the developer"),
                                    tr("Sent. Your reference is") + f" {reference}\n\n" +
                                    tr("Mention it when you describe the problem, on GitHub or to the developer."))

    def save_logs(self):
        folder = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
        try:
            target = log_sharing.save_bundle(folder)
        except Exception as e:
            logging.exception("Couldn't save logs")
            QMessageBox.warning(self, tr("Save logs for a bug report"), tr("Couldn't save the logs") + f":\n{e}")
            return
        QMessageBox.information(self, tr("Save logs for a bug report"),
                                tr("Saved to") + f" {target}\n\n" +
                                tr("Your game session ticket was removed. Attach the zip to a GitHub issue."))

    def backup(self):
        stats.backup_stats(force=True)
        try:
            match_backup.backup_matches(force=True)
        except Exception:
            pass  # logged there
        self.last_backed_up.setText(tr("Last backup date") + f": {stats.most_recent_backup_date()}")

    def handle_import_progress(self, num, totalsize):
        import_percent = num * 100 / totalsize if totalsize > 0 else 100  # a single record file: 0 of 0
        self.progress.setValue(int(import_percent))
        if num >= totalsize:
            self.progress.close()
