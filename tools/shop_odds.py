"""
Answers questions about the shop's odds from the shop-draw data set (tools/shop_draws.py builds it; docs/shop-odds.md
describes it).

    venv/Scripts/python tools/shop_odds.py tiers [--level 4] [--spells]   # what each level's shop is made of
    venv/Scripts/python tools/shop_odds.py card "Lady of the Lake"        # chance per roll, rolls for 50% / 90%
    venv/Scripts/python tools/shop_odds.py luck "Lady of the Lake"        # was I unlucky? (your last game)
    venv/Scripts/python tools/shop_odds.py luck Juliet --log PATH --game 2   # a game in another log (1 = its first)

The model, from the data (docs/shop-odds.md has the evidence): each shop slot is drawn on its own, every card of a
tier is equally likely, and how often each tier comes up depends on your level. So a card's chance in one slot is
its tier's share of the slots at your level divided by the cards in that tier: that uses every draw of the tier, not
just the card's own. The card's own count is shown beside it as a check. A quest character can't be drawn once you
have bought it. Only plain draws count (a turn's start or a roll, with no hero, treasure or spell changing the shop).
"""
import argparse
import difflib
import math
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import shop_draws  # noqa: E402

LEVELS = range(2, 7)
# Modifiers that only take tiers out of the shop: the rest keep their odds among themselves (checked: at level 6 these
# shops are 54/27/19% tiers 4/5/6, against 50/29/21% from plain shops).
LOWEST_TIER = {'StaffoftheOldToad': 4, "Pan'sShadow": 4}


@dataclass
class CardInfo:
    card: str
    name: str
    type: str
    tier: int
    quest: bool


class Odds:
    def __init__(self, db_path: Path):
        if not db_path.exists():
            sys.exit(f'No data set at {db_path}: build it with tools/shop_draws.py')
        self.db = sqlite3.connect(db_path)
        self.cards = {row[0]: CardInfo(row[0], row[1], row[2], row[3], bool(row[4])) for row in self.db.execute(
            'SELECT card, name, type, tier, quest FROM cards WHERE in_pool = 1 AND type IN ("Character", "Spell")')}
        self.pool: Dict[Tuple[str, int], int] = {}  # (type, tier) -> cards that can be offered
        for card in self.cards.values():
            self.pool[(card.type, card.tier)] = self.pool.get((card.type, card.tier), 0) + 1
        self.slots: Dict[Tuple[str, int], int] = {}  # (type, level) -> slots drawn, in plain draws
        self.tier_draws: Dict[Tuple[str, int, int], int] = {}  # (type, level, tier) -> slots holding that tier
        self.card_draws: Dict[Tuple[str, int], int] = {}  # (card, level) -> slots holding it
        self.refreshes: Dict[Tuple[str, int], int] = {}  # (type, level) -> plain refreshes that drew that type
        for card_type, level, tier, card, n in self.db.execute(
                'SELECT type, level, tier, card, COUNT(*) FROM draws WHERE normal = 1 GROUP BY 1, 2, 3, 4'):
            self.slots[(card_type, level)] = self.slots.get((card_type, level), 0) + n
            self.tier_draws[(card_type, level, tier)] = self.tier_draws.get((card_type, level, tier), 0) + n
            self.card_draws[(card, level)] = n
        for card_type, level, n in self.db.execute(
                'SELECT d.type, d.level, COUNT(DISTINCT d.refresh) FROM draws d WHERE d.normal = 1 GROUP BY 1, 2'):
            self.refreshes[(card_type, level)] = n

    def find(self, text: str) -> CardInfo:
        key = text.replace(' ', '').lower()
        for card in self.cards.values():
            if key in (card.card.lower(), card.name.replace(' ', '').lower()):
                return card
        if not shop_draws.GOLDEN_NAMES:
            shop_draws.load_cards()  # (fills GOLDEN_NAMES: Triply is golden Dumbledwarf)
        golden = {name.lower(): card for name, card in shop_draws.GOLDEN_NAMES.items()}.get(key)
        if golden in self.cards:
            return self.cards[golden]
        close = difflib.get_close_matches(text, [c.name for c in self.cards.values()], n=5, cutoff=0.5)
        sys.exit(f'No card {text!r} that the shop sells.' + (f' Did you mean: {", ".join(close)}?' if close else ''))

    def slots_per_refresh(self, card_type: str, level: int) -> float:
        refreshes = self.refreshes.get((card_type, level), 0)
        return self.slots.get((card_type, level), 0) / refreshes if refreshes else 0.0

    def per_slot(self, card: CardInfo, level: int, lowest_tier: int = 1) -> float:
        """The chance that one slot of that type holds this card, at this level (with no tier under lowest_tier)."""
        if card.tier > level or card.tier < lowest_tier:
            return 0.0
        slots = sum(n for (card_type, lv, tier), n in self.tier_draws.items()
                    if card_type == card.type and lv == level and tier >= lowest_tier)
        if not slots:
            return 0.0
        return self.tier_draws.get((card.type, level, card.tier), 0) / slots / self.pool[(card.type, card.tier)]

    def per_refresh(self, card: CardInfo, level: int, slots: Optional[float] = None) -> float:
        slots = self.slots_per_refresh(card.type, level) if slots is None else slots
        return 1 - (1 - self.per_slot(card, level)) ** slots


def rolls_for(chance: float, per_refresh: float) -> Optional[int]:
    """Refreshes for at least `chance` of seeing the card at least once."""
    if per_refresh <= 0:
        return None
    if per_refresh >= 1:
        return 1
    return math.ceil(math.log(1 - chance) / math.log(1 - per_refresh))


def pct(p: float) -> str:
    return f'{100 * p:.1f}%' if p >= 0.001 else f'{100 * p:.2f}%'


def cmd_tiers(odds: Odds, levels: List[int], card_type: str):
    for level in levels:
        slots = odds.slots.get((card_type, level), 0)
        if not slots:
            print(f'level {level}: no plain {card_type.lower()} draws in the data')
            continue
        per = odds.slots_per_refresh(card_type, level)
        print(f'\nlevel {level}: {slots} {card_type.lower()} slots in {odds.refreshes[(card_type, level)]} refreshes '
              f'(~{per:.1f} a refresh)')
        print(f'  tier  share   cards  one card/slot  one card/refresh  50% after  any of the tier/refresh')
        for tier in range(1, 7):
            n = odds.tier_draws.get((card_type, level, tier), 0)
            if not n:
                continue
            share = n / slots
            cards = odds.pool.get((card_type, tier), 0)
            one = share / cards
            one_refresh = 1 - (1 - one) ** per
            any_refresh = 1 - (1 - share) ** per
            print(f'  {tier:>4}  {pct(share):>6}  {cards:>5}  {pct(one):>13}  {pct(one_refresh):>16}  '
                  f'{rolls_for(.5, one_refresh):>6} rf  {pct(any_refresh):>10}')


def cmd_card(odds: Odds, card: CardInfo):
    print(f'{card.name}: tier {card.tier} {card.type.lower()}, one of {odds.pool[(card.type, card.tier)]} in its tier'
          + ('; a quest character: not offered again once you buy it' if card.quest else ''))
    print('  level  per slot  per refresh  50% after  90% after   (its own draws: seen / expected)')
    for level in LEVELS:
        if card.tier > level or not odds.slots.get((card.type, level)):
            continue
        per_slot = odds.per_slot(card, level)
        per_refresh = odds.per_refresh(card, level)
        seen = odds.card_draws.get((card.card, level), 0)
        expected = per_slot * odds.slots[(card.type, level)]
        print(f'  {level:>5}  {pct(per_slot):>8}  {pct(per_refresh):>11}  {rolls_for(.5, per_refresh):>6} rf  '
              f'{rolls_for(.9, per_refresh):>6} rf   ({seen} / {expected:.0f})')
    print('  (rf = refreshes: a turn\'s new shop or a roll. A turn with frozen cards draws fewer slots.)')


def poisson_binomial(ps: List[float]) -> List[float]:
    """P(exactly k successes) for independent trials with these chances."""
    dist = [1.0]
    for p in ps:
        new = [0.0] * (len(dist) + 1)
        for k, q in enumerate(dist):
            new[k] += q * (1 - p)
            new[k + 1] += q * p
        dist = new
    return dist


def cmd_luck(odds: Odds, cards: List[CardInfo], log: Path, game_number: Optional[int]):
    with open(log, encoding='utf-8', errors='replace') as f:
        games = shop_draws.read_games(f, shop_draws.load_cards(), 'own')
    if not games:
        sys.exit(f'No shop turns in {log}')
    game = games[(game_number or len(games)) - 1]
    print(f'{log.name}, game {games.index(game) + 1} of {len(games)}: {game.hero}, {game.rounds} rounds, '
          f'{len(game.refreshes)} refreshes')
    for card in cards:
        chances, seen = [], 0
        bought_at = None
        skipped = {}
        for r in game.refreshes:
            if card.quest and card.card in r.quests_bought:
                bought_at = bought_at or r.round
                continue
            slots = sum(d['type'] == card.type for d in r.draws)
            if not slots:
                continue
            lowest = 1
            if not r.normal(card.type):
                kind = {'Character': 'characters', 'Spell': 'spells'}[card.type]
                changing = [m for m in r.modifiers if shop_draws.SHOP_MODIFIERS[m] == kind]
                if r.trigger in shop_draws.NORMAL_TRIGGERS and changing and all(m in LOWEST_TIER for m in changing):
                    lowest = max(LOWEST_TIER[m] for m in changing)
                else:
                    reason = r.trigger if r.trigger not in shop_draws.NORMAL_TRIGGERS else ', '.join(changing)
                    skipped[reason] = skipped.get(reason, 0) + 1
                    continue
            chances.append(1 - (1 - odds.per_slot(card, r.level, lowest)) ** slots)
            seen += any(d['card'] == card.card for d in r.draws)
        note = ('  Not counted: ' + ', '.join(f'{n} ({why})' for why, n in sorted(skipped.items()))
                + ' — refreshes the odds don\'t cover.') if skipped else None
        if not chances:
            print(f'\n{card.name}: no refreshes where it could be offered that the odds cover')
            if note:
                print(note)
            continue
        dist = poisson_binomial(chances)
        expected = sum(chances)
        at_most = sum(dist[:seen + 1])
        at_least = sum(dist[seen:])
        print(f'\n{card.name} (tier {card.tier}): in {seen} of {len(chances)} refreshes where it could have been; '
              f'{expected:.1f} expected' + (f' (bought in round {bought_at}, so not offered after)' if bought_at else ''))
        if seen == 0:
            print(f'  Chance of never seeing it in those refreshes: {pct(dist[0])}.')
        else:
            print(f'  Chance of seeing it {seen} times or fewer: {pct(at_most)}; {seen} or more: {pct(at_least)}.')
        if note:
            print(note)
        verdict = 'unlucky' if at_most < .1 else 'lucky' if at_least < .1 else 'about normal'
        print(f'  Verdict: {verdict}' + (' (in the worst 10% of games like it)' if verdict == 'unlucky' else
                                        ' (in the best 10% of games like it)' if verdict == 'lucky' else '') + '.')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--data', type=Path, default=shop_draws.DEFAULT_OUT)
    sub = ap.add_subparsers(dest='command', required=True)
    tiers = sub.add_parser('tiers', help="each level's shop by tier")
    tiers.add_argument('--level', type=int, choices=LEVELS)
    tiers.add_argument('--spells', action='store_true', help='spell slots instead of characters')
    card = sub.add_parser('card', help="a card's chance per roll at each level")
    card.add_argument('card')
    luck = sub.add_parser('luck', help='how often a game showed a card, against the odds')
    luck.add_argument('cards', nargs='+')
    luck.add_argument('--log', type=Path, default=shop_draws.GAME_LOGS / 'Player.log')
    luck.add_argument('--game', type=int, help='which game in the log, from 1 (default: the last)')
    a = ap.parse_args(argv)
    odds = Odds(a.data)
    if a.command == 'tiers':
        cmd_tiers(odds, [a.level] if a.level else list(LEVELS), 'Spell' if a.spells else 'Character')
    elif a.command == 'card':
        cmd_card(odds, odds.find(a.card))
    else:
        cmd_luck(odds, [odds.find(c) for c in a.cards], a.log, a.game)
    return 0


if __name__ == '__main__':
    sys.exit(main())
