import json
import logging
import math
import os.path
import shutil
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd
from sbbtracker import accounts, history_index
from sbbtracker.utils import asset_utils
import sbbtracker.paths as paths
from sbbtracker.paths import backup_dir, statsfile, stats_format


headings = ["Hero", "# Matches", "Avg Place", "Top 4", "Wins", "Net MMR"]
stats_per_page = 20

pd.options.mode.chained_assignment = None

THIS_SESSION = "this-session"  # a start date meaning "games recorded since the tracker started"
session_games = set()

stats_columns = ['StartingHero', 'EndingHero', 'Placement', 'Timestamp', '+/-MMR', 'SessionId', 'Mode', 'AccountId']
history_columns = ['StartingHero', 'EndingHero', 'Placement', '+/-MMR', 'Mode']
UNKNOWN_MODE = '-'  # matches recorded before game modes were tracked
ALL_MODES = None  # mode filter value meaning "every mode except practice and group games"
PRACTICE_MODE = 'Practice'
GROUP_MODE = 'Group'
# Group lobbies (custom games with friends) are recorded as "Group"; versions 4.17.0-4.17.3 recorded them as "Other".
GROUP_MODES = (GROUP_MODE, 'Other')
# Practice (bot) and group games don't count toward win rates, hero picks, graphs or the All Hero Challenge
# unless their own filter is picked. Practice games aren't saved at all unless the user turns that on, and are
# hidden from Match History while it's off.
UNCOUNTED_MODES = GROUP_MODES + (PRACTICE_MODE,)
filterable_modes = ['Ranked', 'SBB99', PRACTICE_MODE, GROUP_MODE]


def counted_games(df: pd.DataFrame):
    return df[~df['Mode'].isin(UNCOUNTED_MODES)]


def showing_practice():
    from sbbtracker import settings
    return settings.get(settings.track_practice)


def normalize_types(df: pd.DataFrame):
    """Placement and MMR as whole numbers. New matches arrive as strings from the log; mixing the two made
    comparisons like Placement == 1 miss them until the next restart (or until some other view happened to convert
    the column). Rows without a readable placement are dropped."""
    df = df.copy()
    df['Placement'] = pd.to_numeric(df['Placement'], errors='coerce')
    df = df.dropna(subset=['Placement'])
    df['Placement'] = df['Placement'].astype('int64')
    mmr = pd.to_numeric(df['+/-MMR'], errors='coerce').fillna(0)
    df['+/-MMR'] = mmr.astype('int64') if (mmr % 1 == 0).all() else mmr
    return df


def fill_blanks(df: pd.DataFrame):
    """An empty field reads back from the file as NaN. Only a match without a placement or an ending hero is
    unusable (normalize_types drops the former). Dropping every row with any blank lost matches for good: the next
    save rewrote the file without them."""
    df = df.dropna(subset=['EndingHero']).copy()
    for column, blank in (('StartingHero', ' '), ('SessionId', ' '), ('Timestamp', "1973-01-01"),
                          ('Mode', UNKNOWN_MODE), ('AccountId', '')):
        df[column] = df[column].fillna(blank)
    return df


def format_mmr(value):
    value = float(value)
    return str(int(value)) if value.is_integer() else str(round(value, 2))


def sorting_key(sort_col: int):
    """
    @param sort_col: the column to sort
    @return: the key function for sorting a column
    """
    if sort_col == 0:
        return str
    elif sort_col == 2:
        return lambda x: float(x) if float(x) > 0 else float("inf")
    else:
        return float


def adjust_legacy_df(df: pd.DataFrame):
    if 'SessionId' not in df.columns:
        df['SessionId'] = ' '
    if 'Timestamp' not in df.columns:
        #  Pre-timestamp data gets an empty-timestamp column
        df["Timestamp"] = "1973-01-01"
    if '+/-MMR' not in df.columns:
        #  Pre-MMR data gets 0 MMR for each game
        df["+/-MMR"] = "0"
    if 'Mode' not in df.columns:
        df['Mode'] = UNKNOWN_MODE
    # an empty field reads back as NaN, and rows with NaN are dropped on load: never let Mode cause that
    df['Mode'] = df['Mode'].fillna(UNKNOWN_MODE)
    if 'AccountId' not in df.columns:
        #  Before accounts were recorded: worked out where it can be (PlayerStats.fill_in_accounts), blank otherwise
        df['AccountId'] = ''
    if 'Hero' in df.columns:
        #  Legacy data
        df = df.rename({'Hero': "EndingHero"}, axis='columns')
        df["StartingHero"] = " "
        df = df[stats_columns]
    #  clean up empty timestamps into some old time (that I thought was unix epoch but was off by 3 years lol)
    df['Timestamp'] = df['Timestamp'].fillna("1973-01-01").replace(r'^\s*$', "1973-01-01", regex=True)
    #  Grandmother IS Big Bad Wolf
    df['EndingHero'] = df['EndingHero'].replace('Big Bad Wolf', 'Grandmother')
    for hero_type in ['StartingHero', 'EndingHero']:
        # The Sphinx was improperly named for a time
        df[hero_type] = df[hero_type].replace('Sphinx', 'The Sphinx')
        # snow angel renamed to phoenix angel
        df[hero_type] = df[hero_type].replace('Snow Angel', 'Phoenix Angel')
    return df


def newest_backup():
    """Full path of the most recent stats backup (raises if there is none)."""
    backups = sorted(backup_dir.glob("backup*.csv"), key=os.path.getmtime, reverse=True)
    if not backups:
        raise FileNotFoundError("no stats backup")
    return str(backups[0])


def read_stats_file(path):
    """The match history in a stats file or backup. Raises if it can't be read or isn't a match history."""
    df = adjust_legacy_df(pd.read_csv(str(path), dtype={'AccountId': str}))  # (an id of digits, or like 12E34, isn't a number)
    if not set(stats_columns).issubset(df.columns):
        raise ValueError(f"{path} is not a match history")
    return df


def load_newest_readable_backup():
    """Backups are tried newest first: the newest can be a copy of the very file that just failed to load."""
    backups = sorted(backup_dir.glob("backup*.csv"), key=os.path.getmtime, reverse=True)
    for backup in backups:
        try:
            df = read_stats_file(backup)
            logging.warning(f"Loaded the match history from the backup {backup.name}")
            return df
        except Exception:
            logging.exception(f"Couldn't load the backup {backup.name}")
    raise FileNotFoundError("no readable stats backup")


def backup_stats(force=False):
    daily_file = backup_dir.joinpath("backup_" + date.today().strftime("%Y-%m-%d") + stats_format)
    if (not daily_file.exists() or force) and statsfile.exists():
        try:
            read_stats_file(statsfile)
        except Exception:
            # Never back up a file that can't be read: it would become the newest backup, the one that is
            # loaded in its place, and push a good one out of the seven that are kept.
            logging.exception("The stats file can't be read, so it was not backed up")
            return
        # we haven't written the backup today lets do it (or we're forcing an overwrite)
        backups = list(backup_dir.glob("backup*.csv"))
        backups.sort(reverse=True)
        shutil.copy(statsfile, daily_file)
        if len(backups) > 7:
            # we have reached the max number of backups, delete the oldest ones
            for old_backup in backups[-(len(backups) - 7):]:
                os.remove(old_backup)


def most_recent_backup_date():
    backups = list(backup_dir.glob("backup*.csv"))
    if backups:
        sorted_by_recent = sorted(backups, key=os.path.getmtime, reverse=True)
        timestamp = os.path.getmtime(sorted_by_recent[0])
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
    else:
        return "Never"


class PlayerStats:
    """
    A class for loading, storing, and manipulating a player's match history and its relevant stats
    """
    def __init__(self):
        # Set when the stats file couldn't be read: "backup" (a backup is shown instead) or "empty" (none could be
        # read either). The next save keeps a copy of the file before replacing it.
        self.unreadable = None
        if os.path.exists(statsfile):
            try:
                self.df = read_stats_file(statsfile)
            except Exception:
                logging.exception("Error loading stats file. Attempting to load backup.")
                try:
                    self.df = load_newest_readable_backup()
                    self.unreadable = "backup"
                except Exception:
                    logging.exception("Couldn't load backup. Starting a new stats file")
                    self.df = pd.DataFrame(columns=stats_columns)
                    self.unreadable = "empty"
        else:
            self.df = pd.DataFrame(columns=stats_columns)
        self.df = normalize_types(fill_blanks(self.df)).reset_index(drop=True)  # cleanup any weird stats

    def export(self, filepath: Path):
        self.df.to_csv(filepath, index=False)

    def save(self):
        backup_stats()
        # Written next to the stats file and swapped in with os.replace, which is atomic. (shutil.move from the
        # temp folder is not on Windows: it can't rename over an existing file, so it copied over the live one,
        # and being killed part way left a cut-off history.)
        with NamedTemporaryFile(delete=False, mode='w', newline='', dir=str(Path(statsfile).parent),
                                prefix="stats-", suffix=".tmp") as temp_file:
            self.df.to_csv(temp_file, index=False)
            temp_name = temp_file.name
        try:
            with open(temp_name) as file:
                df = pd.read_csv(file)
            if set(stats_columns).issubset(df.columns):
                if self.unreadable and os.path.exists(statsfile):
                    # It may hold games no backup has, and may not even be damaged (another program had it locked).
                    # If the copy fails the file isn't replaced, and the next save tries again.
                    copy = Path(statsfile).with_name(f"stats-damaged-{datetime.now():%Y-%m-%d-%H%M%S}{stats_format}")
                    shutil.copy2(statsfile, copy)
                    logging.warning(f"Kept the stats file that couldn't be read as {copy.name}")
                    self.unreadable = None
                os.replace(temp_name, statsfile)
                history_index.on_stats_saved()
        except:
            logging.exception("Couldn't save stats correctly")
        finally:
            if os.path.exists(temp_name):  # not moved into place: don't leave a copy per game in the temp folder
                try:
                    os.remove(temp_name)
                except OSError:
                    pass

    def delete(self):
        history_index.on_history_cleared(self.df['SessionId'].tolist())  # backs up, then deletes the match files
        self.df = pd.DataFrame(columns=stats_columns)

    def history(self):
        """The matches Match History lists: practice games only while saving them is turned on."""
        df = self.of_account()
        return df if showing_practice() else df[df['Mode'] != PRACTICE_MODE]

    def of_account(self):
        """The matches of the account chosen in the account selector (all of them unless one is)."""
        return accounts.limit(self.df)

    def account_games(self):
        """The ids of the chosen account's matches, for the views that read the history index; None for all."""
        return None if accounts.chosen_ids(self.df) is None else set(self.of_account()['SessionId'].astype(str).str.strip())

    def get_num_pages(self):
        return math.ceil(len(self.history().index) / stats_per_page)

    def get_page(self, page_num: int):
        history = self.history()
        start_index = len(history.index) - stats_per_page * page_num
        end_index = len(history.index) - stats_per_page * (page_num - 1)
        adjusted_start = start_index if start_index > 0 else 0
        match_stats = history[adjusted_start:end_index][::-1].loc[:, history_columns].values.tolist()
        padding = [["", "", "", "", ""] for _ in range(stats_per_page - len(match_stats))]
        match_stats += padding
        return match_stats

    def get_page_games(self, page_num: int) -> list:
        """The games get_page lists (newest first), as dicts with SessionId, Mode, Timestamp, StartingHero, EndingHero
        and Placement: for what a row of Match History opens (the fight replay). Short of a full page, not padded."""
        history = self.history()
        start_index = len(history.index) - stats_per_page * page_num
        end_index = len(history.index) - stats_per_page * (page_num - 1)
        return history[max(start_index, 0):end_index][::-1].to_dict('records')

    def get_page_session_ids(self, page_num: int) -> list:
        """The game id of each row get_page gives ("" for the padding)."""
        history = self.history()
        start_index = max(0, len(history.index) - stats_per_page * page_num)
        end_index = len(history.index) - stats_per_page * (page_num - 1)
        ids = [str(session_id).strip() for session_id in history[start_index:end_index][::-1]['SessionId'].tolist()]
        return ids + [""] * (stats_per_page - len(ids))

    def has_match(self, session_id: str) -> bool:
        return session_id in self.df['SessionId'].values

    def update_stats(self, starting_hero: str, ending_hero: str, placement: str, mmr_change: str, session_id: str,
                     timestamp: date = None, mode: str = UNKNOWN_MODE, account_id: str = '') -> bool:
        """Add a finished match. Returns whether it was added (False for a match already in the history)."""
        account_id = accounts.clean(account_id)
        if mmr_change is None or mmr_change == "":
            mmr_change = 0
        # (the MMR change is not required: it is the number 0 when the results had no rank change, e.g. against
        # bots, and requiring it left those games out of the history)
        if not self.has_match(session_id) and starting_hero and ending_hero and placement and session_id:
            if timestamp is None:
                timestamp = datetime.now()
            if ending_hero == "Big Bad Wolf":
                ending_hero = "Grandmother"
            row = pd.DataFrame([{"StartingHero": starting_hero, "EndingHero": ending_hero, "Placement": placement,
                                 "Timestamp": timestamp.strftime("%Y-%m-%d"), "+/-MMR": mmr_change,
                                 "SessionId": session_id, "Mode": mode or UNKNOWN_MODE,
                                 "AccountId": account_id}])
            self.df = normalize_types(pd.concat([self.df, row], ignore_index=True))
            session_games.add(session_id)
            self.save()
            return True
        logging.warning("Not adding a match that is incomplete or already in the history")
        return False

    def generate_stats(self, sort_col: int, sort_asc: bool, df=None):
        """Per-hero rows (by starting hero, then by ending hero), each list headed by an "All Heroes" row.
        One groupby per hero type rather than a scan of every match per hero."""
        if df is None:
            df = self.of_account()
        placement = df["Placement"]
        mmr = df["+/-MMR"]
        top4 = placement <= 4
        wins = placement == 1
        stats = []
        for hero_type in ["StartingHero", "EndingHero"]:
            grouped = pd.DataFrame({"hero": df[hero_type], "placement": placement, "top4": top4, "wins": wins,
                                    "mmr": mmr}).groupby("hero")
            matches, avgs = grouped["placement"].count(), grouped["placement"].mean()
            top4s, win_counts, net_mmrs = grouped["top4"].sum(), grouped["wins"].sum(), grouped["mmr"].sum()
            data = []
            for value in asset_utils.hero_list:
                hero = value['Name']
                if value['InPool']:
                    if hero in matches.index and matches[hero] > 0:
                        data.append([hero, str(int(matches[hero])), str(round(avgs[hero], 2)),
                                     str(int(top4s[hero])), str(int(win_counts[hero])), format_mmr(net_mmrs[hero])])
                    else:
                        data.append([hero, "0", "0", "0", "0", "0"])

            padding = [["", "", "", "", "", ""] for _ in range(asset_utils.get_num_heroes() - len(data))]
            data = data + padding
            global_avg = round(placement.mean(), 2) if len(df) else 0
            if isinstance(global_avg, float) and math.isnan(global_avg):
                global_avg = 0

            sorter = sorting_key(sort_col)
            data = sorted(data, key=lambda x: sorter(x[sort_col]), reverse=sort_asc)
            data.insert(0, ["All Heroes", str(len(df)), str(global_avg), str(int(top4.sum())), str(int(wins.sum())),
                            format_mmr(mmr.sum())])
            stats.append(data)
        return stats

    def generate_around_the_world_stats(self, df=None):
        from sbbtracker import settings

        if df is None:
            df = self.of_account()
            if df is not self.df:
                df = df.reset_index(drop=True)  # (a first win is given as the game's number, here the account's own)
            df = counted_games(df)

        winners = list()
        yet_to_win = list()

        # Configuration
        strict_mode = settings.get(settings.atw_strict_mode)
        start_date = settings.get(settings.atw_start_date)

        heroes = list(filter(lambda x:x['InPool'] == True, asset_utils.hero_list))
        heroes.sort(key = lambda x:x["Name"])

        # Filter to relevant timeframe
        games = df[df["Timestamp"].astype(str) >= start_date]
        if strict_mode:
            # the hero has to be kept to the end (Mask can't be: it always becomes another hero)
            games = games[(games["StartingHero"] == games["EndingHero"]) | (games["StartingHero"] == "Mask")]
        # One pass over the history, rather than several filters of it per hero: with ~50 heroes that was the
        # slowest step of building the main window, and it runs again at every hero pick and game end.
        placements_by_hero = {hero: placements
                              for hero, placements in games.groupby("StartingHero", sort=False)["Placement"]}

        for hero_dict in heroes:
            hero = hero_dict['Name']
            placements = placements_by_hero.get(hero)
            if placements is None:
                yet_to_win.append([hero, 0])
                continue
            won = placements.to_numpy() == 1
            wins = int(won.sum())
            if wins:
                first = int(won.argmax())  # position of the first win among this hero's games
                first_win = int(placements.index[first]) + 1  # the game's number in the whole match history
                winners.append([hero, len(placements), wins, first_win, first + 1])
            else:
                yet_to_win.append([hero, len(placements)])

        #winners_df = pd.DataFrame(winners, columns = ['Hero', 'Total Plays', 'Wins', 'First Win', 'Attempts'])
        #yet_to_win_df = pd.DataFrame(yet_to_win, columns = ['Hero', 'Attempts'])

        return winners, yet_to_win

    def select(self, start_date, end_date, mode=ALL_MODES):
        """Matches played between start_date and end_date (inclusive, "YYYY-MM-DD") in the given mode. With no mode,
        every mode except practice and group games. Only the chosen account's."""
        df = self.of_account()
        if start_date == THIS_SESSION:
            df = df[df['SessionId'].isin(session_games)]
        elif str(start_date) > "1973-01-01":
            dates = df['Timestamp'].astype(str).str[:10]
            df = df[(dates >= str(start_date)) & (dates <= str(end_date))]
        if mode is ALL_MODES:
            df = counted_games(df)
        elif mode == GROUP_MODE:
            df = df[df['Mode'].isin(GROUP_MODES)]
        else:
            df = df[df['Mode'] == mode]
        return df

    def filter(self, start_date, end_date, sort_col: int, sort_asc: bool, mode=ALL_MODES):
        return self.generate_stats(sort_col, sort_asc, self.select(start_date, end_date, mode))

    def get_stats_for_hero(self, start_date, end_date, hero_name, mode=ALL_MODES):
        df = self.select(start_date, end_date, mode)
        placements = df.loc[df['StartingHero'] == hero_name, 'Placement']
        avg_place = round(placements.mean(), 2) if len(placements) else 0.00
        num_matches = len(placements)
        histogram = np.histogram(placements, bins=range(1, 10))
        return avg_place, num_matches, histogram

    def delete_entry(self, row, reverse=False):
        """Delete the match at `row` of Match History (counted from the newest when reverse)."""
        history = self.history()
        index = len(history.index) - row - 1 if reverse else row
        if not 0 <= index < len(history.index):
            return  # an empty row of the table: a negative index would delete a match from the other end
        session_id = self.df.loc[history.index[index], 'SessionId']
        # renumbered: the All Hero Challenge reads a match's number in the history from its row label
        self.df = self.df.drop(history.index[index]).reset_index(drop=True)
        history_index.on_match_deleted(session_id)  # its match file and index entry go too

    def import_matches(self, found, options):
        """Add the games read from the game's record files (record_import.find_games) that aren't in the history
        yet, each at its place in date order, and save once. Returns (record file -> outcome, ids added)."""
        from sbbtracker import record_import
        df, outcomes, added = record_import.merge(self.df, found, options)
        if added:
            self.df = normalize_types(df).reset_index(drop=True)
            self.save()
            # (they have no match file, so the index's save hook alone wouldn't add them)
            history_index.on_matches_imported(self.df[self.df['SessionId'].isin(added)].to_dict("records"))
        return outcomes, added

    def fill_in_accounts(self, games) -> int:
        """Give the matches without an account theirs, where the game's record files (record_import.FoundGame) or the
        saved matches tell. Returns how many got one."""
        for game in games:
            accounts.remember(game.account_id, game.name, game.time.strftime("%Y-%m-%d"))
        found = accounts.work_out(self.df, games)
        if found:
            self.df['AccountId'] = [found.get(label, account) for label, account in self.df['AccountId'].items()]
            self.save()
        logging.info(f"Worked out the account of {len(found)} matches; {accounts.unmatched(self.df)} unknown")
        return len(found)

    def save_match_info(self, match_info, session_id):
        # written next to it and swapped in (see save): a crash mid-write left a cut-off file
        match_file = paths.matches_dir.joinpath(f"{session_id}.json")
        with NamedTemporaryFile(delete=False, mode='w', dir=str(paths.matches_dir), prefix="match-",
                                suffix=".tmp") as temp_file:
            json.dump(match_info, temp_file)
            temp_name = temp_file.name
        try:
            os.replace(temp_name, match_file)
        finally:
            if os.path.exists(temp_name):
                os.remove(temp_name)
        rows = self.df[self.df['SessionId'] == session_id]
        history_index.on_match_saved(session_id, match_info, rows.iloc[-1].to_dict() if len(rows) else None)

