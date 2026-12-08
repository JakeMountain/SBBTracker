"""
Boards for the simulator checks: a few made by hand to exercise summons, supports and slays, plus every fight in
the committed test logs (tests/fixtures/logs), and in any logs given. Each is the simulator's input dict.
"""
import gzip
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))


def c(id, pos, a, h, golden=False, tribes=(), cost=3):
    return dict(id=id, position=pos, attack=a, health=h, golden=golden, cost=cost, tribes=list(tribes),
                quest_counter=0)


HAND_MADE = {
    'summon': {
        'p1': dict(hero='SBB_HERO_MRSCLAUS', level=6, spells=['SBB_SPELL_FALLINGSTARS'], hand=[],
                   treasures=['SBB_TREASURE_SUMMONINGCIRCLE', 'SBB_TREASURE_HELMOFCOMMAND'], characters=[
                c('SBB_CHARACTER_BABYBEAR', 1, 6, 6, tribes=['animal', 'good']),
                c('SBB_CHARACTER_PAPABEAR', 2, 12, 12, tribes=['animal', 'good']),
                c('SBB_CHARACTER_MAMABEAR', 3, 10, 10, tribes=['animal', 'good']),
                c('SBB_CHARACTER_HUNGRYHUNGRYHIPPOCAMPUS', 4, 8, 8, tribes=['animal', 'good']),
                c('SBB_CHARACTER_PROSPERO', 5, 14, 20, tribes=['animal', 'good', 'mage']),
                c('SBB_CHARACTER_BLACKCAT', 6, 4, 4, tribes=['animal', 'evil']),
                c('SBB_CHARACTER_PRINCESSPEEP', 7, 3, 3, tribes=['animal', 'good']),
            ]),
        'p2': dict(hero='SBB_HERO_DRACULA', level=6, spells=[], hand=[],
                   treasures=['SBB_TREASURE_BANNEROFCOMMAND', 'SBB_TREASURE_RINGOFREVENGE'], characters=[
                c('SBB_CHARACTER_SHADOWASSASSIN', 1, 20, 15, tribes=['monster', 'evil']),
                c('SBB_CHARACTER_WRETCHEDMUMMY', 2, 15, 18, tribes=['monster', 'evil']),
                c('SBB_CHARACTER_DOOMBREATH', 3, 25, 25, tribes=['dragon', 'evil']),
                c('SBB_CHARACTER_HUMPTYDUMPTY', 4, 10, 10, tribes=['egg', 'good']),
                c('SBB_CHARACTER_BABAYAGA', 5, 6, 12, tribes=['mage', 'evil']),
                c('SBB_CHARACTER_RIVERWISHMERMAID', 6, 5, 10, tribes=['good']),
                c('SBB_CHARACTER_FRIENDLYGHOST', 7, 5, 5, tribes=['evil']),
            ]),
    },
    'support': {
        'p1': dict(hero='SBB_HERO_GANDALF', level=5, spells=[], hand=[],
                   treasures=['SBB_TREASURE_HELMOFCOMMAND', 'SBB_TREASURE_TREASURECHEST',
                              'SBB_TREASURE_BANNEROFCOMMAND'], characters=[
                c('SBB_CHARACTER_SHADOWASSASSIN', 1, 3, 30, tribes=['evil']),
                c('SBB_CHARACTER_SHADOWASSASSIN', 2, 3, 30, tribes=['evil']),
                c('SBB_CHARACTER_SHADOWASSASSIN', 3, 3, 30, tribes=['evil']),
                c('SBB_CHARACTER_SHADOWASSASSIN', 4, 3, 30, tribes=['evil']),
                c('SBB_CHARACTER_RIVERWISHMERMAID', 5, 5, 5),
                c('SBB_CHARACTER_BABAYAGA', 6, 3, 6, golden=True),
                c('SBB_CHARACTER_BABAYAGA', 7, 3, 6, golden=True),
            ]),
        'p2': dict(hero='SBB_HERO_MERLIN', level=5, spells=[], hand=[], treasures=['SBB_TREASURE_EASTEREGG'],
                   characters=[c('SBB_CHARACTER_BABYBEAR', i, 2, 3, tribes=['animal', 'good']) for i in range(1, 8)]),
    },
    'slay': {
        'p1': dict(hero='SBB_HERO_FALLENANGEL', level=6, spells=[], hand=[],
                   treasures=['SBB_TREASURE_CLOAKOFTHEASSASSIN', 'SBB_TREASURE_SWORDOFFIREANDICE'], characters=[
                c('SBB_CHARACTER_LANCELOT', 1, 20, 20, tribes=['royal', 'good']),
                c('SBB_CHARACTER_THECHUPACABRA', 2, 15, 15, tribes=['monster', 'evil']),
                c('SBB_CHARACTER_WORLDSERPENT', 3, 30, 30, tribes=['monster', 'evil']),
                c('SBB_CHARACTER_POLYWOGGLE', 4, 8, 8, tribes=['animal']),
                c('SBB_CHARACTER_QUEENOFHEARTS', 5, 10, 10, tribes=['royal', 'evil']),
                c('SBB_CHARACTER_WATERWRAITH', 6, 10, 20, tribes=['monster', 'evil']),
                c('SBB_CHARACTER_GOODWITCHOFTHENORTH', 7, 6, 10, tribes=['mage', 'good']),
            ]),
        'p2': dict(hero='SBB_HERO_KRAMPUS', level=6, spells=[], hand=[], treasures=['SBB_TREASURE_PHOENIXFEATHER'],
                   characters=[
                       c('SBB_CHARACTER_ECHOWOODSHAMBLER', 1, 10, 30, tribes=['treant']),
                       c('SBB_CHARACTER_KINGTREE', 2, 0, 40, tribes=['treant']),
                       c('SBB_CHARACTER_RAZORLEAFOAK', 3, 10, 30, tribes=['treant']),
                       c('SBB_CHARACTER_BABYROOT', 4, 0, 20, tribes=['treant']),
                       c('SBB_CHARACTER_ROTTENAPPLETREE', 5, 0, 20, tribes=['treant']),
                       c('SBB_CHARACTER_ELDERTREANT', 6, 0, 20, tribes=['treant']),
                       c('SBB_CHARACTER_FRIENDLYTREE', 7, 1, 20, tribes=['treant']),
                   ]),
    },
}


def log_fights(log):
    """[(round, your player id, simulator input, your result or None, damage)] for every fight in a log (.log or
    .log.gz). The result is 'win', 'tie' or 'loss'."""
    from sbbtracker import sim_input
    from sbbtracker.parsers import log_parser
    log = Path(log)
    if log.suffix == '.gz':
        unpacked = Path(tempfile.mkdtemp()).joinpath(log.stem)
        unpacked.write_bytes(gzip.decompress(log.read_bytes()))
        log = unpacked
    fights, me, rnd = [], None, 0
    for update in log_parser.replay(log):
        if update.job == log_parser.JOB_PLAYERINFO and update.state.current_player:
            me = update.state.playerid
        elif update.job == log_parser.JOB_ROUNDINFO:
            rnd = update.state.round_num
        elif update.job == log_parser.JOB_BOARDINFO:
            fights.append([rnd, me, sim_input.to_sim_input(update.state), None, 0])
        elif update.job == log_parser.JOB_FIGHTRESULT and fights and fights[-1][3] is None:
            state = update.state
            fights[-1][3] = 'tie' if state.draw else 'win' if state.won else 'loss' if state.lost else None
            fights[-1][4] = state.damage
    return [tuple(fight) for fight in fights]


def load_boards(logs=()):
    """name -> simulator input: the hand-made boards, the committed test logs' fights, and the given logs'."""
    boards = {f'hand_{name}': data for name, data in HAND_MADE.items()}
    sources = sorted(REPO.joinpath('tests', 'fixtures', 'logs').glob('*.log.gz')) + [Path(log) for log in logs]
    for source in sources:
        for i, (rnd, _, data, _, _) in enumerate(log_fights(source)):
            boards[f'{source.name.split(".")[0]}_{i}_r{rnd}'] = data
    return boards
