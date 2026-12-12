"""
Shop luck: in one game, how often the shop offered copies of the units on your board and bench, against what the odds
expect (sbbtracker/shop_odds.py). Copies of what you hold are what make pairs and triples, so this is "did my triples
come early or late". No Qt: the Shop tab shows it.

The rules:
* A unit counts while you hold at least one non-golden copy of it on your board or bench. Once it's golden it stops
  counting (you don't need more copies), and starts again if you buy another copy.
* Every character slot of every shop you saw is one chance for each unit you held then, at that slot's odds for your
  level. A shop with two copies of a unit counts two.
* Only shops the odds cover count: a turn's start or a roll, with nothing in play that changes which characters can be
  offered. Staff of the Old Toad and Pan's Shadow only take tiers out, so their shops count with those tiers gone.
  Spells' refills, Goldilocks' shop, Pied Piper's extra Animal and The Fates' destined character don't.
* Quest characters aren't offered again once bought, so they don't count.

The result is a percentile: how many games like this one (same shops, same units) would have offered fewer copies.
50% is exactly average; 90% means only 1 game in 10 would have been luckier.
"""
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

from sbbtracker import shop_log, shop_odds

# Modifiers that only take tiers out of the shop: their shops keep the rest's odds (docs/shop-odds.md, finding 7)
LOWEST_TIER = {'StaffoftheOldToad': 4, "Pan'sShadow": 4}


@dataclass
class UnitLuck:
    card: str  # the log's name, no spaces
    name: str
    tier: int
    shops: int = 0  # shops counted while you held it
    offered: int = 0  # copies those shops offered
    expected: float = 0.0
    chances: List[Tuple[int, float]] = field(default_factory=list)  # (slots, chance a slot) of each shop counted

    @property
    def percentile(self) -> float:
        return percentile(self.chances, self.offered)


@dataclass
class ShopLuck:
    hero: str
    rounds: int
    units: List[UnitLuck]
    shops: int  # shops counted
    skipped: Dict[str, int]  # why -> shops not counted, though you held units then
    offered: int
    expected: float
    percentile: float

    @property
    def verdict(self) -> str:
        return verdict(self.percentile)


def verdict(p: float) -> str:
    return ('unlucky' if p < .1 else 'a bit unlucky' if p < .3 else 'lucky' if p > .9 else 'a bit lucky' if p > .7
            else 'about average')


def percentile(chances: Iterable[Tuple[int, float]], seen: int) -> float:
    """P(fewer than `seen`) + half P(exactly `seen`), for independent slots with these chances: where `seen` falls
    among the games these shops could have given (0.5 = the middle)."""
    dist = [1.0] + [0.0] * (seen + 1)  # dist[k]: P(k so far); the last entry holds "more than seen"
    for slots, p in chances:
        for _ in range(slots):
            for k in range(len(dist) - 1, -1, -1):
                stay = dist[k] * (1 - p) if k < len(dist) - 1 else dist[k]
                dist[k] = stay + (dist[k - 1] * p if k else 0.0)
    return sum(dist[:seen]) + 0.5 * dist[seen]


def counted(refresh: shop_log.Refresh) -> Tuple[Optional[int], Optional[str]]:
    """(lowest tier the shop could offer, None) for a shop the odds cover, else (None, why not)."""
    if refresh.trigger not in shop_log.NORMAL_TRIGGERS:
        return None, 'spell refills' if refresh.trigger.startswith('spell:') else 'other shops'
    changing = [m for m in refresh.modifiers if shop_log.SHOP_MODIFIERS[m] == 'characters']
    if any(m not in LOWEST_TIER for m in changing):
        return None, ', '.join(m for m in changing if m not in LOWEST_TIER)
    return max([shop_odds.TIERS[0]] + [LOWEST_TIER[m] for m in changing]), None


def game_luck(game: shop_log.Game, cards: Dict[str, shop_log.Card], sizes=None) -> ShopLuck:
    sizes = sizes or shop_odds.pool_sizes()
    units: Dict[str, UnitLuck] = {}
    skipped: Dict[str, int] = {}
    shops = 0
    for refresh in game.refreshes:
        slots = sum(d['type'] == shop_odds.CHARACTER for d in refresh.draws)
        held = [cards[name] for name in refresh.held if name in cards and cards[name].type == shop_odds.CHARACTER
                and cards[name].in_pool and not cards[name].quest]
        if not slots or not held:
            continue
        lowest, why = counted(refresh)
        if lowest is None:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        shops += 1
        for card in held:
            p = shop_odds.card_per_slot(shop_odds.CHARACTER, card.tier, refresh.level, sizes, lowest)
            if p <= 0:
                continue
            unit = units.setdefault(card.card, UnitLuck(card.card, card.name, card.tier))
            unit.shops += 1
            unit.offered += sum(d['card'] == card.card for d in refresh.draws)
            unit.expected += slots * p
            unit.chances.append((slots, p))
    ordered = sorted(units.values(), key=lambda u: (-u.expected, u.name))
    offered = sum(u.offered for u in ordered)
    return ShopLuck(game.hero, game.rounds, ordered, shops, skipped, offered, sum(u.expected for u in ordered),
                    percentile([c for u in ordered for c in u.chances], offered))


def from_log_text(text: str) -> Optional[ShopLuck]:
    """The shop luck of the last game in a log's text, or None if it has no shops."""
    cards = shop_log.load_cards()
    games = shop_log.read_games(text.splitlines(), cards, 'own')
    return game_luck(games[-1], cards) if games else None
