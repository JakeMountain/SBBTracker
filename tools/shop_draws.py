"""
Builds the shop-draw data set: every card the shop offered you, from game logs, in one SQLite file (and CSVs), for
working out the shop's odds. docs/shop-odds.md describes the tables and has example queries; tools/shop_odds.py
answers the common questions.

    venv/Scripts/python tools/shop_draws.py                    # your logs + shared logs -> ../data/shop-draws.sqlite
    venv/Scripts/python tools/shop_draws.py LOG [LOG ...]      # other logs too (folders are searched for Player*.log)
    venv/Scripts/python tools/shop_draws.py --out data.sqlite --csv

What counts as a draw: a card created in your shop (`ActionCreateCard ...<U>:Shop[n]`) followed at once by its
FX_SHOPROLL_ENTER effect. That leaves out the cards kept by a freeze (sent again at the start of a turn, with no
effect) and cards put in the shop by other cards (Lonely Prince's Frog Prince). Draws come in refreshes: the start of
a turn, a paid roll (ActionRoll), or a refill after a spell is cast; each refresh says which.

Some heroes, treasures and spells change what the shop offers (SHOP_MODIFIERS, from the cards' text). Each refresh
lists the ones in play, and `normal` marks the refreshes that are plain shop draws for characters (a turn's start or a
roll, nothing changing which characters or how many); `normal_spells` the same for spells. Use those for the odds.

No player names or session ids are stored: games are named by a hash of their first shop cards' ids.
"""
import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parent
CARD_FILE = REPO / 'assets' / 'CardFile.txt'
DEFAULT_OUT = WORKSPACE / 'data' / 'shop-draws.sqlite'
GAME_LOGS = Path.home() / 'AppData' / 'LocalLow' / 'Good Luck Games' / 'Storybook Brawl'
SHARED_LOGS = WORKSPACE / 'shared-logs'

LINE = re.compile(r'\[RECV\] @\d+ \[(\w+)\] ?(.*)')
CARD = re.compile(r'^(\S+?)<([0-9a-f]{8})> .*?<U>:(\w+)\[(\d+)\]')
FLAGS = re.compile(r'Flags:\+(\S+)')

# What changes the shop's draws, by card text. 'characters': which characters, or how many, can be offered;
# 'spells': the same for spells. (Effects on stats, cost or golden don't change the odds and aren't listed.)
SHOP_MODIFIERS = {
    'StaffoftheOldToad': 'characters',  # treasure: level 2 and 3 characters no longer appear
    "Pan'sShadow": 'characters',  # hero, from level 4: level 2 and 3 characters no longer appear
    'Goldilocks': 'characters',  # hero: the next shop after a level up is all characters of your level
    'PiedPiper': 'characters',  # hero: an extra Animal
    'TheFates': 'characters',  # hero: a turn's first shop includes the destined character
    "Fool'sGold": 'spells',  # treasure: no spells
    'BigBookofSpells': 'spells',  # treasure: an extra spell
    'PotionMaster': 'spells',  # hero: an extra spell
    'TheSphinx': 'spells',  # hero: an extra spell at 20 Health or less
}
NORMAL_TRIGGERS = ('turn', 'roll')
SPELL_ROLLS = ('spell:DrinkMePotion',)  # spells whose cast is followed by a roll of their own  # (a spell's refill, Drink Me Potion's all-spell shop, Masquerade Ball: not normal)

SCHEMA = """
CREATE TABLE cards (
    card TEXT PRIMARY KEY,   -- the name as the log writes it (no spaces): what draws.card holds
    name TEXT,               -- the name as the card shows it
    card_id TEXT,            -- SBB_CHARACTER_...
    type TEXT,               -- Character, Spell, ...
    tier INTEGER,            -- the card's level, 1-6
    in_pool INTEGER,         -- 1 if CardFile.txt says it can be offered
    quest INTEGER            -- 1 for a quest character: no longer offered once you've bought it this game
);
CREATE TABLE games (
    game TEXT PRIMARY KEY,
    source TEXT,             -- own (this machine's game logs) or shared (logs players shared)
    queue TEXT,              -- e.g. 8P_RANKED_Atlantis, when known (shared logs say; own logs don't)
    hero TEXT,
    rounds INTEGER,
    refreshes INTEGER,
    draws INTEGER
);
CREATE TABLE refreshes (
    refresh INTEGER PRIMARY KEY,
    game TEXT,
    round INTEGER,
    level INTEGER,           -- your level when the shop was drawn
    trigger TEXT,            -- turn (start of a turn), roll (a paid roll), spell:<Name> (a refill after a cast)
    characters INTEGER,      -- characters drawn
    spells INTEGER,          -- spells drawn
    golden INTEGER,          -- golden cards drawn
    kept INTEGER,            -- cards kept from before (a freeze); only ever at the start of a turn
    hero TEXT,
    treasures TEXT,          -- your treasures then, comma-separated
    quests_bought TEXT,      -- quest characters you had bought this game before this refresh, comma-separated
    modifiers TEXT,          -- SHOP_MODIFIERS in play, comma-separated
    normal INTEGER,          -- 1: a plain draw of characters (turn or roll, no character modifier)
    normal_spells INTEGER    -- 1: a plain draw of spells (turn or roll, no spell modifier)
);
CREATE TABLE draws (
    refresh INTEGER,
    game TEXT,
    round INTEGER,
    level INTEGER,
    trigger TEXT,
    slot INTEGER,            -- 0-4 characters, 5-6 spells
    card TEXT,
    type TEXT,
    tier INTEGER,
    golden INTEGER,
    quest INTEGER,
    normal INTEGER,          -- the refresh's normal (a character) or normal_spells (a spell)
    attack INTEGER,
    health INTEGER,
    cost INTEGER
);
CREATE INDEX draws_card ON draws (card, level);
CREATE INDEX draws_refresh ON draws (refresh);
CREATE INDEX refreshes_level ON refreshes (level, trigger);
"""


@dataclass
class Card:
    card: str
    name: str
    card_id: str
    type: str
    tier: int
    in_pool: bool
    quest: bool


def load_cards(path: Path = CARD_FILE) -> Dict[str, Card]:
    """Log name -> the regular card. A golden card with a name of its own (Triply, golden Dumbledwarf) maps to its
    regular card too: draws name the regular card and say golden."""
    cards: Dict[str, Card] = {}
    goldens = []
    with open(path, encoding='utf-8') as f:
        header = f.readline().rstrip('\n').split('|')
        for line in f:
            row = dict(zip(header, line.rstrip('\n').split('|')))
            log_name = row['Name'].replace(' ', '')
            if row.get('Golden or regular') != 'Regular':
                goldens.append((log_name, row['Id'].replace('GOLDEN_', '', 1)))
                continue
            quest = row['Type'] == 'Character' and 'Quest' in row.get('Keywords', '').split(' - ')
            cards.setdefault(log_name, Card(log_name, row['Name'], row['Id'], row['Type'], int(row['Level']),
                                            row['InPool'] == 'True', quest))
    by_id = {card.card_id: card for card in cards.values()}
    for log_name, regular_id in goldens:
        if log_name not in cards and regular_id in by_id:
            GOLDEN_NAMES[log_name] = by_id[regular_id].card
    return cards


GOLDEN_NAMES: Dict[str, str] = {}  # log name of a golden card named apart -> its regular card's log name


@dataclass
class Refresh:
    round: int
    level: int
    trigger: str
    hero: str
    treasures: List[str]
    quests_bought: List[str]
    modifiers: List[str]
    draws: List[dict] = field(default_factory=list)
    kept: int = 0

    def normal(self, card_type: str) -> bool:
        """A plain shop draw for this type of card: a turn's start or a roll, with nothing in play that changes which
        cards of the type can be offered, or how many."""
        kind = {'Character': 'characters', 'Spell': 'spells'}.get(card_type)
        return self.trigger in NORMAL_TRIGGERS and kind is not None \
            and all(SHOP_MODIFIERS[m] != kind for m in self.modifiers)


@dataclass
class Game:
    source: str
    queue: Optional[str]
    hero: str = ''
    rounds: int = 0
    refreshes: List[Refresh] = field(default_factory=list)
    first_uids: List[str] = field(default_factory=list)

    @property
    def game_id(self) -> str:
        return 'g' + hashlib.sha256(','.join(self.first_uids[:12]).encode()).hexdigest()[:12]


def read_games(lines: Iterable[str], cards: Dict[str, Card], source: str, queue: Optional[str] = None) -> List[Game]:
    """The shop draws of every game in a log."""
    actions = [m.groups() for m in (LINE.search(line) for line in lines) if m]
    games: List[Game] = []
    game: Optional[Game] = None
    refresh: Optional[Refresh] = None
    in_shop = False
    level = 0
    round_number = 0
    trigger = 'turn'
    treasures: Dict[str, str] = {}  # uid -> name of your treasures
    places: Dict[str, tuple] = {}  # uid -> (name, zone) of your cards, outside fights
    quests_bought: List[str] = []
    health = 40
    leveled_up = False  # since the last shop drawn (Goldilocks)

    def modifiers() -> List[str]:
        active = [name for name in treasures.values() if name in SHOP_MODIFIERS]
        hero = game.hero
        if hero in ('PiedPiper', 'PotionMaster') or (hero == "Pan'sShadow" and level >= 4) \
                or (hero == 'Goldilocks' and leveled_up) or (hero == 'TheSphinx' and health <= 20) \
                or (hero == 'TheFates' and trigger == 'turn'):
            active.append(hero)
        return sorted(set(active))

    def close():
        nonlocal refresh, leveled_up
        if refresh is not None and (refresh.draws or refresh.kept):
            # Goldilocks' all-your-level shop is the next whole one: a turn whose shop was frozen, or a spell's
            # refill, leaves it for the next roll (seen in both Goldilocks games here).
            whole = refresh.trigger in NORMAL_TRIGGERS and refresh.draws and not refresh.kept
            if game.hero == 'Goldilocks' and not whole and 'Goldilocks' in refresh.modifiers:
                refresh.modifiers.remove('Goldilocks')
            game.refreshes.append(refresh)
            if whole and 'Goldilocks' in refresh.modifiers:
                leveled_up = False  # (used up; a level up after this refresh was made waits for the next one)
        refresh = None

    def new_refresh():
        nonlocal refresh
        close()
        refresh = Refresh(round_number, level, trigger, game.hero, sorted(treasures.values()), sorted(quests_bought),
                          modifiers())

    for i, (action, rest) in enumerate(actions):
        if action == 'ActionConnectionInfo':
            close()
            game = Game(source, queue)
            games.append(game)
            in_shop, level, round_number, trigger = False, 0, 0, 'turn'
            treasures, places, quests_bought, health, leveled_up = {}, {}, [], 40, False
            continue
        if game is None:
            continue
        if action == 'ActionEnterShopPhase':
            in_shop = True
            new_level = int(re.search(r'Level:(\d+)', rest).group(1))
            if level and new_level > level:
                leveled_up = True  # (your level ups at the start of a turn are only seen here, never as ModifyLevel)
            level = new_level
            health = int(re.search(r'Health:(-?\d+)', rest).group(1))
            found = re.search(r'Round:(\d+)', rest)
            round_number = int(found.group(1)) if found else round_number + 1
            game.rounds = max(game.rounds, round_number)
            hero = re.search(r'TeamAlign:\S+ (\S+?)<', rest)
            if hero:
                game.hero = hero.group(1)
            trigger = 'turn'
            new_refresh()
        elif action == 'ActionEnterBrawlPhase':
            close()
            in_shop = False
        elif not in_shop:
            continue
        elif action == 'ActionRoll':
            if refresh is not None and not refresh.draws and refresh.trigger in SPELL_ROLLS:
                continue  # the spell's own roll (Drink Me Potion: a shop of spells), not a plain one
            trigger = 'roll'
            new_refresh()
        elif action == 'ActionCastSpell':
            trigger = 'spell:' + rest.split('<', 1)[0]
            new_refresh()
        elif action == 'ActionModifyLevel' and '<U>' in rest:
            level += int(rest.split('LEVEL', 1)[1])
            leveled_up = True
            if refresh is not None and not refresh.draws:
                refresh.level = level  # (nothing is drawn by a level up: the next draws are at the new level)
                refresh.modifiers = modifiers()
        elif action == 'ActionMoveCard':
            moved = re.match(r'(\S+?)<([0-9a-f]{8})> --> (\w+)', rest)
            if moved and moved.group(2) in places:
                name, zone = places[moved.group(2)]
                if zone == 'Shop' and moved.group(3) in ('Hand', 'Char') and name in cards and cards[name].quest \
                        and name not in quests_bought:
                    quests_bought.append(name)
                places[moved.group(2)] = (name, moved.group(3))
        elif action == 'ActionRemoveCard':
            uid = re.search(r'<([0-9a-f]{8})>', rest)
            if uid:
                treasures.pop(uid.group(1), None)
        elif action == 'ActionCreateCard':
            created = CARD.match(rest)
            if not created:
                continue
            name, uid, zone, slot = created.group(1), created.group(2), created.group(3), int(created.group(4))
            places[uid] = (name, zone)
            if zone == 'Treasure':
                treasures[uid] = name
                if refresh is not None and not refresh.draws:
                    refresh.treasures = sorted(treasures.values())
                    refresh.modifiers = modifiers()
                continue
            if zone != 'Shop':
                continue
            following = actions[i + 1] if i + 1 < len(actions) else ('', '')
            drawn = following[0] == 'ActionPlayFX' and following[1].startswith('FX_SHOPROLL_ENTER') \
                and '<%s>' % uid in following[1]
            if not drawn:
                if following[0] != 'ActionPlayFX' and refresh is not None and refresh.trigger == 'turn':
                    refresh.kept += 1
                continue
            if refresh is None:
                trigger = 'other'
                new_refresh()
            golden_name = name in GOLDEN_NAMES
            name = GOLDEN_NAMES.get(name, name)
            card = cards.get(name)
            stats = re.search(r'\] (\d+)/(\d+) ', rest)
            cost = re.search(r'Cost:(-?\d+)', rest)
            flags = FLAGS.search(rest)
            refresh.draws.append({
                'slot': slot, 'card': name, 'type': card.type if card else None, 'tier': card.tier if card else None,
                'golden': int(golden_name or bool(flags and 'G' in flags.group(1))), 'quest': int(bool(card and card.quest)),
                'attack': int(stats.group(1)) if stats else None, 'health': int(stats.group(2)) if stats else None,
                'cost': int(cost.group(1)) if cost else None})
            if len(game.first_uids) < 12:
                game.first_uids.append(uid)
    close()
    return [g for g in games if g.refreshes]


def find_logs(paths: List[Path]) -> List[tuple]:
    """(log, source, queue) for each log: a folder is searched for Player*.log."""
    found = []
    for path in paths:
        logs = sorted(path.rglob('Player*.log')) if path.is_dir() else [path]
        for log in logs:
            source = 'shared' if SHARED_LOGS in log.resolve().parents else 'own'
            queue = None
            match_file = log.with_name('match.json')
            if match_file.exists():
                try:
                    queue = json.loads(match_file.read_text(encoding='utf-8')).get('queue')
                except (OSError, ValueError):
                    pass
            found.append((log, source, queue))
    return found


def build(logs: List[tuple], out: Path, cards: Dict[str, Card], write_csv: bool = False) -> dict:
    games: Dict[str, Game] = {}
    for log, source, queue in logs:
        with open(log, encoding='utf-8', errors='replace') as f:
            for game in read_games(f, cards, source, queue):
                games.setdefault(game.game_id, game)  # (the same game in two logs, e.g. one you also shared)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    db = sqlite3.connect(out)
    db.executescript(SCHEMA)
    db.executemany('INSERT INTO cards VALUES (?,?,?,?,?,?,?)',
                   [(c.card, c.name, c.card_id, c.type, c.tier, int(c.in_pool), int(c.quest)) for c in cards.values()])
    refresh_id = 0
    for game_id, game in games.items():
        draws = sum(len(r.draws) for r in game.refreshes)
        db.execute('INSERT INTO games VALUES (?,?,?,?,?,?,?)',
                   (game_id, game.source, game.queue, game.hero, game.rounds, len(game.refreshes), draws))
        for r in game.refreshes:
            refresh_id += 1
            normal = {'Character': int(r.normal('Character')), 'Spell': int(r.normal('Spell'))}
            db.execute('INSERT INTO refreshes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (
                refresh_id, game_id, r.round, r.level, r.trigger,
                sum(d['type'] == 'Character' for d in r.draws), sum(d['type'] == 'Spell' for d in r.draws),
                sum(d['golden'] for d in r.draws), r.kept, r.hero, ','.join(r.treasures), ','.join(r.quests_bought),
                ','.join(r.modifiers), normal['Character'], normal['Spell']))
            db.executemany('INSERT INTO draws VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', [
                (refresh_id, game_id, r.round, r.level, r.trigger, d['slot'], d['card'], d['type'], d['tier'],
                 d['golden'], d['quest'], normal.get(d['type'], 0), d['attack'], d['health'], d['cost'])
                for d in r.draws])
    db.commit()
    if write_csv:
        for table in ('cards', 'games', 'refreshes', 'draws'):
            cursor = db.execute(f'SELECT * FROM {table}')
            with open(out.with_name(f'{out.stem}-{table}.csv'), 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow([c[0] for c in cursor.description])
                writer.writerows(cursor)
    summary = dict(db.execute("""SELECT 'games', COUNT(*) FROM games UNION ALL SELECT 'refreshes', COUNT(*) FROM
                                 refreshes UNION ALL SELECT 'draws', COUNT(*) FROM draws""").fetchall())
    summary['unknown cards'] = db.execute('SELECT COUNT(*) FROM draws WHERE type IS NULL').fetchone()[0]
    db.close()
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='*', type=Path, help='more logs or folders (your game logs and the shared logs '
                                                       'are always read)')
    ap.add_argument('--out', type=Path, default=DEFAULT_OUT)
    ap.add_argument('--csv', action='store_true', help='also write each table as a CSV beside it')
    a = ap.parse_args(argv)
    paths = [p for p in (GAME_LOGS, SHARED_LOGS) if p.exists()] + a.logs
    logs = find_logs(paths)
    summary = build(logs, a.out, load_cards(), a.csv)
    print(f'{len(logs)} logs -> {a.out}: ' + ', '.join(f'{v} {k}' for k, v in summary.items()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
