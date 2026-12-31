"""
Which game account each match was played on, for people with more than one: another person on the same PC, or an
account from before the 2023 shutdown (docs/data-sources.md, "Accounts"). No Qt.

`stats.csv` holds each match's account id (`AccountId`, blank when it isn't known) and is never changed by what is
chosen here. The rest is in the settings: the name each account was last seen with, the accounts the user combined
(sets of ids; an account is in at most one), and the account the stats are limited to.
"""
import json
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from sbbtracker import paths, settings

COLUMN = "AccountId"
_ID = re.compile(r"[0-9A-Fa-f]{16}|[0-9A-Fa-f]{32}")
# The original servers gave accounts 16 digits; the revived game's have 32.
OLD_ID_LENGTH = 16
# "<SessionId>-2" is the launch's third game, and "-record" one the importer had to number itself (record_import)
_GAME_SUFFIX = re.compile(r"(-\d{1,3})?(-record)?$")
_DISPLAY_NAME = re.compile(r'"display-name": ("(?:[^"\\]|\\.)*")')


@dataclass(frozen=True)
class Group:
    """What the account selector lists: an account, or several the user combined."""
    ids: Tuple[str, ...]  # the one played last first
    games: int
    first: str  # "YYYY-MM-DD"
    last: str

    @property
    def key(self) -> str:
        return self.ids[0]

    @property
    def name(self) -> str:
        if len(self.ids) > 2:
            return f"{name_of(self.key)} + {len(self.ids) - 1}"
        return " + ".join(name_of(account) for account in self.ids)


def clean(account) -> str:
    """The id, or "" for anything that isn't a player's (blank, NaN, a bot)."""
    account = account.strip() if isinstance(account, str) else ""
    return account if _ID.fullmatch(account) else ""


def launch_of(session_id) -> str:
    """The SessionId of the game launch a match belongs to. A launch is one login, so all its games are one account's."""
    return _GAME_SUFFIX.sub("", str(session_id).strip())


# ----- names -----

def remember(account, name, day):
    """`account` was called `name` on `day` ("YYYY-MM-DD"); the latest name is the one shown."""
    account, name = clean(account), str(name or "").strip()
    names = settings.get(settings.account_names)
    if account and name and str(day) >= names.get(account, ("", ""))[1]:
        settings.set_(settings.account_names, {**names, account: [name, str(day)]})


def name_of(account: str) -> str:
    names = settings.get(settings.account_names)
    if account not in names:
        return f"Account {account[:4]}"
    name = names[account][0]
    shared = sum(other[0] == name for other in names.values()) > 1
    return f"{name} ({account[:4]})" if shared else name


# ----- groups -----

def _combined_with(account: str) -> set:
    for ids in settings.get(settings.account_groups):
        if account in ids:
            return set(ids)
    return {account}


def groups(df) -> List[Group]:
    """The accounts in the match history, combined ones as one, the one played last first."""
    known = df[df[COLUMN].map(clean) != ""]
    accounts = {account: (len(days), min(days), max(days)) for account, days in
                known["Timestamp"].astype(str).str[:10].groupby(known[COLUMN])}
    found, seen = [], set()
    for account in sorted(accounts, key=lambda a: (accounts[a][2], accounts[a][0], a), reverse=True):
        if account in seen:
            continue
        ids = [other for other in accounts if other in _combined_with(account)]
        ids.sort(key=lambda a: (accounts[a][2], accounts[a][0], a), reverse=True)
        seen.update(ids)
        found.append(Group(tuple(ids), sum(accounts[i][0] for i in ids), min(accounts[i][1] for i in ids),
                           max(accounts[i][2] for i in ids)))
    return found


def combine(ids: Iterable[str]):
    """Count these accounts as one from now on (with whatever they were already combined with)."""
    together = set()
    for account in ids:
        together |= _combined_with(account)
    others = [group for group in settings.get(settings.account_groups) if not together & set(group)]
    settings.set_(settings.account_groups, others + [sorted(together)] if len(together) > 1 else others)


def separate(ids: Iterable[str]):
    ids = set(ids)
    settings.set_(settings.account_groups,
                  [group for group in settings.get(settings.account_groups) if not ids & set(group)])


# ----- the account the stats are limited to -----

def choose(account: Optional[str]):
    settings.set_(settings.account_filter, account or "")


def chosen_ids(df) -> Optional[set]:
    """The accounts the stats are limited to; None for all (also when the one chosen has no matches left)."""
    account = clean(settings.get(settings.account_filter))
    if not account:
        return None
    ids = _combined_with(account)
    return ids if df[COLUMN].isin(ids).any() else None


def limit(df):
    """The matches of the chosen account."""
    ids = chosen_ids(df)
    return df if ids is None else df[df[COLUMN].isin(ids)]


def unmatched(df) -> int:
    """Matches whose account isn't known: they count only under "All accounts"."""
    return int((df[COLUMN].map(clean) == "").sum())


# ----- "is this also you?" -----

def old_account_question(df) -> Optional[Tuple[Group, Group]]:
    """(the old account, the current one) when there is exactly one of each and the user wasn't asked yet. It has to
    be asked: on a shared PC they can be two people's."""
    found = groups(df)
    if settings.get(settings.asked_old_account) or len(found) != 2 or any(len(group.ids) > 1 for group in found):
        return None
    old = [group for group in found if len(group.key) == OLD_ID_LENGTH]
    new = [group for group in found if len(group.key) != OLD_ID_LENGTH]
    return (old[0], new[0]) if old and new else None


def answer_old_account(df, same_person: bool):
    question = old_account_question(df)
    if question and same_person:
        combine([question[0].key, question[1].key])
    settings.set_(settings.asked_old_account, True)


# ----- working out the account of matches saved before it was recorded -----

def _only(values: Dict[str, set]) -> Dict[str, str]:
    return {key: next(iter(found)) for key, found in values.items() if len(found) == 1}


def saved_display_name(session_id) -> str:
    """The name in a match's saved details, from the start of the file (they are ~35 KB each)."""
    try:
        with open(paths.matches_dir.joinpath(f"{str(session_id).strip()}.json"), encoding="utf-8") as file:
            match = _DISPLAY_NAME.search(file.read(2000))
        return json.loads(match.group(1)).strip() if match else ""
    except (OSError, ValueError):
        return ""


def work_out(df, games, display_name=saved_display_name) -> dict:
    """Row label -> account id, for the rows of the history without one that it can be told for. `games` are the
    game's record files as read (record_import.FoundGame). In order: a record file or known match of the same launch;
    the same result on the same day, for a row without a game id; the name in the match's saved details, when only
    one account had it. What is left stays unknown rather than guessed."""
    from sbbtracker import record_import
    games = [game for game in games if clean(game.account_id)]
    known = {label: account for label, account in df[COLUMN].map(clean).items() if account}
    blank = [label for label in df.index if label not in known]
    if not blank:
        return {}
    launch = {label: launch_of(session_id) for label, session_id in df["SessionId"].items()}
    found = {}

    def by_launch():
        accounts = {}
        for game in games:
            if game.session_id:
                accounts.setdefault(game.session_id, set()).add(game.account_id)
        for label, account in {**known, **found}.items():
            if launch[label]:
                accounts.setdefault(launch[label], set()).add(account)
        accounts = _only(accounts)
        for label in blank:
            if label not in found and launch[label] in accounts:
                found[label] = accounts[launch[label]]

    by_launch()
    without_id = df.loc[[label for label in blank if not launch[label]]]
    results = {}  # (a day with two such games on different accounts tells nothing)
    for game in games:
        if len(without_id) and game.session_id and game.placement is not None:
            row = record_import.is_duplicate(without_id, game)
            if row is not None:
                results.setdefault(without_id.index[row], set()).add(game.account_id)
    found.update(_only(results))

    accounts = {}
    for game in games:
        if game.name:
            accounts.setdefault(game.name.strip(), set()).add(game.account_id)
    for account, (name, _) in settings.get(settings.account_names).items():
        accounts.setdefault(name, set()).add(account)
    accounts = _only(accounts)
    for label in blank:
        if label not in found and launch[label]:
            account = accounts.get(display_name(df.at[label, "SessionId"]))
            if account:
                found[label] = account
    by_launch()
    return found
