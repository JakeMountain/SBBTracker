"""
Your shop, from a game's log: every card the shop offered you, in refreshes (a turn's start, a roll, a spell's refill),
with what was in play that changes the odds, and the units on your board and bench at each one. Used by the Shop tab's
shop luck (sbbtracker/shop_luck.py) and by tools/shop_draws.py, which builds the shop-odds data set (docs/shop-odds.md).

What counts as a draw: a card created in your shop (`ActionCreateCard ...<U>:Shop[n]`) followed at once by its
FX_SHOPROLL_ENTER effect. That leaves out the cards kept by a freeze (sent again at the start of a turn, with no
effect) and cards put in the shop by other cards (Lonely Prince's Frog Prince). No Qt.
"""
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from sbbtracker.shop_odds import card_file_path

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
BOARD_ZONES = ('Char', 'Hand')  # your board and bench
SPELL_ROLLS = ('spell:DrinkMePotion',)  # spells whose cast is followed by a roll of their own  # (a spell's refill, Drink Me Potion's all-spell shop, Masquerade Ball: not normal)



@dataclass
class Card:
    card: str
    name: str
    card_id: str
    type: str
    tier: int
    in_pool: bool
    quest: bool


def load_cards(path: Optional[Path] = None) -> Dict[str, Card]:
    """Log name -> the regular card. A golden card with a name of its own (Triply, golden Dumbledwarf) maps to its
    regular card too: draws name the regular card and say golden."""
    cards: Dict[str, Card] = {}
    goldens = []
    with open(path or card_file_path(), encoding='utf-8') as f:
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
    held: Dict[str, int] = field(default_factory=dict)  # card -> your non-golden copies on board and bench, as drawn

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
    golden: set = set()  # uids of your golden cards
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

    def held() -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for uid, (name, zone) in places.items():
            if zone in BOARD_ZONES and uid not in golden:
                counts[name] = counts.get(name, 0) + 1
        return counts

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
            treasures, places, golden, quests_bought, health, leveled_up = {}, {}, set(), [], 40, False
            continue
        if game is None:
            continue
        if action == 'ActionEnterShopPhase':
            in_shop = True
            places = {uid: place for uid, place in places.items() if place[1] not in BOARD_ZONES}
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
                places.pop(uid.group(1), None)
        elif action == 'ActionCreateCard':
            created = CARD.match(rest)
            if not created:
                continue
            name, uid, zone, slot = created.group(1), created.group(2), created.group(3), int(created.group(4))
            flags = FLAGS.search(rest)
            is_golden = name in GOLDEN_NAMES or bool(flags and 'G' in flags.group(1))
            (golden.add if is_golden else golden.discard)(uid)
            places[uid] = (GOLDEN_NAMES.get(name, name), zone)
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
            if not refresh.draws:
                refresh.held = held()  # (a turn's board is sent before its shop)
            name = GOLDEN_NAMES.get(name, name)
            card = cards.get(name)
            stats = re.search(r'\] (\d+)/(\d+) ', rest)
            cost = re.search(r'Cost:(-?\d+)', rest)
            refresh.draws.append({
                'slot': slot, 'card': name, 'type': card.type if card else None, 'tier': card.tier if card else None,
                'golden': int(is_golden), 'quest': int(bool(card and card.quest)),
                'attack': int(stats.group(1)) if stats else None, 'health': int(stats.group(2)) if stats else None,
                'cost': int(cost.group(1)) if cost else None})
            if len(game.first_uids) < 12:
                game.first_uids.append(uid)
    close()
    return [g for g in games if g.refreshes]
