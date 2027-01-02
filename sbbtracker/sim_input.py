"""
A fight's boards, as the log parser gathers them, turned into the simulator's input. This is the only place the
tracker's parsed cards meet the simulator: the simulator takes plain dicts (sbbfight documents them) and knows
nothing about the parser. No Qt, so it can be tested on its own.

    {player id: {"characters": [{"id": "SBB_CHARACTER_MEDUSA", "attack": 4, "health": 4, "golden": False,
                                 "cost": 4, "position": 1-7, "tribes": ["evil", "monster"], "quest_counter": 0}],
                 "treasures": ["SBB_TREASURE_..."], "hero": "SBB_HERO_...", "spells": ["SBB_SPELL_..."],
                 "level": 2, "hand": [<characters, as above>],
                 (a Captain Croc's character also has "swallowed": [<characters, as above>], when it is known, each
                  with its own stats (own_stats below), and "this_brawl": [attack, health], the part of them that is
                  only for this brawl, when there is one)
                 "spells_cast": n   (yours: the spells you have cast this game, as the log shows them)
                 "forked_spells", "unbought_spells": ["SBB_SPELL_..."]   (those of "spells" that Forking Rod repeats though
                                they cost more than 2, and those that nothing repeats, as they weren't bought; only when
                                it is known and there are any: yours from the shop, an opponent's from a replay)
                 "everywhere": {"monster": [attack, health]}   (what the player's "everywhere" effects give each new
                                card of a tribe, when a fight has shown it: log_parser.EverywhereBonuses)
                 "mihri_buff": n   (King Lion only)
                 "health": 17          (the hero's health: the player's, as the fight starts; Gingerbread Knight)
                 "knocked_out": True   (only when the hero's health is 0 or less: the player is out of the game and
                                        this board is its ghost, which fights without its hero's ability, TO-037)}}

"spells" are the spells on the fight board (one at most: the last one cast) and, when they are known, the others cast that
round that act in the brawl.

Ids are always the card database's SBB_ ids, never the log's card names. matches/*.json saves this, with
"board-format": 2 on the match (older matches saved log names, level 0 and no tribes).
"""
import sbbfight

from sbbtracker.utils import asset_utils


def _golden(card) -> bool:
    return card.is_golden if isinstance(card.is_golden, bool) else str(card.is_golden).lower() == "true"


def _character(card) -> dict:
    character = {
        'id': card.content_id.replace('GOLDEN_', ''),
        'attack': int(card.cardattack) if card.cardattack else 0,
        'health': int(card.cardhealth) if card.cardhealth else 0,
        'golden': _golden(card),
        'cost': int(card.cost),
        'position': int(card.slot) + 1,  # the log's slots are 0-6, the simulator's positions 1-7
        'tribes': [subtype.lower() for subtype in card.subtypes] if card.subtypes else [],
        'quest_counter': int(card.counter) if card.counter else 0,
    }
    if getattr(card, 'swallowed', None) is not None:  # (a Captain Croc whose contents are known: log_parser.Crocs)
        character['swallowed'] = [_swallowed(inside) for inside in card.swallowed]
    return character


def _swallowed(card) -> dict:
    """A card a Captain Croc holds: with the stats it has by itself, and what of them is for this brawl only."""
    character = _character(card)
    if card.own_stats is not None:
        character['attack'], character['health'] = card.own_stats
    if card.this_brawl:
        character['this_brawl'] = [sum(bonus.attack for bonus in card.this_brawl),
                                   sum(bonus.health for bonus in card.this_brawl)]
    return character


def own_stats(board: list, uid: str, spells_cast: int) -> dict:
    """
    {'attack', 'health', 'tribes'} that your character `uid` has by itself, off your side as the shop shows it
    (log_parser.ShopSide.board), with `spells_cast` spells cast by then: the stats shown, less what the board lends
    it. The simulator knows what a board lends (sbbfight.own_stats).
    """
    zone = next(card.zone for card in board if card.card_uid == uid)
    index = [card.card_uid for card in board if card.zone == zone].index(uid)
    (side,) = to_sim_input({'': board}).values()
    return sbbfight.own_stats({**side, 'spells_cast': spells_cast}, {'Char': 'characters', 'Hand': 'hand'}[zone], index)


def _add_spells(player_data: dict, cast: list):
    """What the fight board doesn't say of the spells cast this round (log_parser.ShopSide): `cast`, whose last one is the
    one on the board, if the board has one."""
    on_board = cast[-1] if player_data['spells'] else None
    facts = [(spell, sbbfight.CARDS.get(spell.content_id)) for spell in cast]
    acting = [(spell, card) for spell, card in facts if card is not None and card.for_the_brawl]
    player_data['spells'] = [spell.content_id for spell, _ in acting if spell is not on_board] + player_data['spells']
    for key, spells in (
            ('unbought_spells', [spell.content_id for spell, _ in acting if not spell.bought]),
            # (Forking Rod goes by what you paid, the simulator by the card)
            ('forked_spells', [spell.content_id for spell, card in acting
                               if spell.bought and int(spell.cost or 0) <= 2 < card.cost])):
        if spells:
            player_data[key] = spells


def from_boards(boards: dict) -> dict:
    """The simulator's input for boards whose content ids are already SBB_ ids (see to_sim_input)."""
    sim_data = {}
    for player, cards in boards.items():
        player_data = {'characters': [], 'treasures': [], 'hero': None, 'spells': [], 'level': 0, 'hand': []}
        hero_counter = 0
        spells_this_round = None
        for card in cards:
            if card.zone == 'Char':
                player_data['characters'].append(_character(card))
            elif card.zone == 'Treasure':
                player_data['treasures'].append(card.content_id)
            elif card.zone == 'Hero':
                player_data['hero'] = card.content_id
                hero_counter = card.counter
                if card.cardhealth is not None:  # (the hero's health is the player's: Gingerbread Knight)
                    player_data['health'] = int(card.cardhealth)
                    if int(card.cardhealth) <= 0:
                        player_data['knocked_out'] = True
                player_data['level'] = int(card.level) if getattr(card, 'level', None) else 0
                if getattr(card, 'spells_cast', None) is not None:  # (yours: log_parser.ShopSide)
                    player_data['spells_cast'] = card.spells_cast
                spells_this_round = getattr(card, 'spells_this_round', None)
                if getattr(card, 'everywhere', None):  # (what a fight showed: log_parser.EverywhereBonuses)
                    player_data['everywhere'] = {tribe: list(bonus) for tribe, bonus in card.everywhere.items()}
            elif card.zone == 'Spell' or (card.zone == 'NONE' and '_SPELL_' in card.content_id):
                player_data['spells'].append(card.content_id)
            elif card.zone == 'Hand':
                character = _character(card)
                if getattr(card, 'assumed', False):
                    # Known from what a fight showed: the card as it came out, before its side's auras (a real hand
                    # card is shown with them: Player.work_out_own_stats)
                    character['own_stats'] = True
                player_data['hand'].append(character)
        if spells_this_round:
            _add_spells(player_data, spells_this_round)
        if player_data['hero'] == 'SBB_HERO_KINGLION':
            player_data['mihri_buff'] = int(hero_counter) if hero_counter and int(hero_counter) > 0 else 0
        sim_data[player] = player_data
    return sim_data


def to_sim_input(boards: dict) -> dict:
    """The simulator's input for a fight's boards as the log parser gives them. The boards aren't changed."""
    return from_boards(asset_utils.replace_template_ids(boards))
