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
import json
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from sbbtracker.shop_log import (  # noqa: E402,F401  (the reader lives in the tracker; these names are re-exported)
    CARD, FLAGS, GOLDEN_NAMES, LINE, NORMAL_TRIGGERS, SHOP_MODIFIERS, SPELL_ROLLS, Card, Game, Refresh, load_cards,
    read_games)

WORKSPACE = REPO.parent
DEFAULT_OUT = WORKSPACE / 'data' / 'shop-draws.sqlite'
GAME_LOGS = Path.home() / 'AppData' / 'LocalLow' / 'Good Luck Games' / 'Storybook Brawl'
SHARED_LOGS = WORKSPACE / 'shared-logs'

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
