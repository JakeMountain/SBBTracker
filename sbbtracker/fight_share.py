"""
What the fight replay hands to other people, both anonymized: a plain-text report of a fight at one step (to paste
into a bug report or a chat with the maintainer) and a fight's log lines (to become a regression test). No Qt, so the
fight replay window and the tests share it.

The report says Me and Opponent, never a name or account id. The fight log is made by anonymize.Anonymizer, like
the committed test logs, and checked for what it must not hold (leaks).
"""
import gzip
import re
from pathlib import Path
from typing import Optional

from sbbtracker import version
from sbbtracker.anonymize import Anonymizer
from sbbtracker.fight_replay import (CharView, DetailedReplay, LoggedFight, card_name, describe_divergence, old_rules_words,
                                     read_fights_text)
from sbbtracker.parsers import log_parser

# --- the report --------------------------------------------------------------------------------------------------


def simulator_version() -> str:
    try:
        from importlib.metadata import version as installed
        return installed('sbbbattlesim')
    except Exception:
        return 'unknown'


def _chars(chars: list) -> str:
    return ', '.join(f"{c.slot}: {c.name}{' (golden)' if c.golden else ''} {c.attack}/{c.health}"
                     f"{'' if c.alive else ' (dead)'}" for c in chars) or 'nothing'


def _side_board(detail: DetailedReplay, side) -> list:
    out = []
    for player, view in detail.players.items():
        out.append(f'  {view.label}: {_chars(side.board.get(player, []))}')
    return out


def report_text(detail: DetailedReplay, step: int, note: str = '') -> str:
    """A plain-text description of a fight and one of its steps, anonymized (Me and Opponent). `note` is what the
    user typed about what looks wrong."""
    fight, replay = detail.fight, detail.replay
    result = {'win': 'Me won', 'loss': 'Opponent won', 'tie': 'a tie'}.get(fight.result, 'unknown')
    status = {'clean': 'the simulator matches the log at every step',
              'diverged': f'the simulator first differs at step {replay.divergence.step} '
                          f'({replay.divergence.aspect})' if replay.divergence else 'diverged',
              'skipped': f'not replayed ({replay.reason})'}[replay.status]
    if replay.old_rules:
        status += f', under rules the game has since changed: {old_rules_words(replay.old_rules)}'
    out = [f'SBBTracker fight report (tracker {version.__version__}, simulator {simulator_version()})',
           f'Fight: round {fight.round}, result in the log: {result}, damage {fight.damage}',
           f'Replay: {status}', '',
           'Boards at the start of the fight']
    for view in detail.players.values():
        out += [f'{view.label}: {view.hero_name}, level {view.level}',
                f'  Treasures: {", ".join(view.treasure_names()) or "none"}',
                f'  Spells: {", ".join(view.spell_names()) or "none"}',
                f'  Characters: {_chars(view.start)}']
    step = max(0, min(step, len(detail.steps) - 1))
    current = detail.steps[step]
    out += ['', f'Step {step} of {max(detail.log_steps, detail.sim_steps) - 1} '
                f'(the log has {detail.log_steps} steps, the simulator {detail.sim_steps})']
    for title, side in (('Log', current.log), ('Simulator', current.sim)):
        out.append(f'{title} events:')
        out += [f'  {line}' for line in side.events] if side and side.events else ['  none']
        out.append(f'{title} boards after this step:')
        out += _side_board(detail, side) if side else ['  (no such step)']
    beats = detail.beats(step)
    if len(beats) > 1:  # (what happened in order, the two sides' effects matched by the card that acted)
        out.append('This step beat by beat (log | simulator):')

        def said(side):
            if side is None:
                return '(no such step)'
            return side.caption if side.beat is not None else '-'
        out += [f'  {n}. {said(b.log)} | {said(b.sim)}' for n, b in enumerate(beats)]
    out.append('Differences at this step:')
    out += [f'  {detail.describe_key(key)}: {", ".join(aspects)}' for key, aspects in current.differences.items()] \
        or ['  none']
    if replay.divergence:
        out += ['', 'Divergence: ' + describe_divergence(detail)]
    if note.strip():
        out += ['', f'What looks wrong: {note.strip()}']
    return '\n'.join(out) + '\n'


# --- a fight's log, for a test -----------------------------------------------------------------------------------

_BRAWL = f'[{log_parser.EVENT_ENTERBRAWLPHASE}]'
_SHOP = f'[{log_parser.EVENT_ENTERSHOPPHASE}]'
_CONNECTION = f'[{log_parser.EVENT_CONNINFO}]'


def _same(a: LoggedFight, b: LoggedFight) -> bool:
    return (a.data == b.data and a.result == b.result and a.winner == b.winner and a.damage == b.damage
            and [s.stats for s in a.steps] == [s.stats for s in b.steps]
            and [s.attack for s in a.steps] == [s.attack for s in b.steps])


def fight_lines(fight: LoggedFight) -> list:
    """The log's lines that rebuild this fight and nothing else: its game's lines up to the fight's end, without the
    events of the fights before it (they were only other fights' events). If that doesn't read back as the same fight
    the game's lines up to its end are kept whole."""
    lines = fight.lines[:fight.end_line]
    start = max((i for i, line in enumerate(lines[:fight.brawl_line]) if _CONNECTION in line), default=0)
    if start and 'REQUEST MATCHMAKER FOR' in lines[start - 1]:
        start -= 1
    game = lines[start:]
    kept, in_fight, brawl = [], False, fight.brawl_line - 1 - start
    for i, line in enumerate(game):
        if i < brawl and _BRAWL in line:
            in_fight = True
            kept.append(line)
        elif i < brawl and _SHOP in line:
            in_fight = False
            kept.append(line)
        elif not in_fight or i >= brawl:
            kept.append(line)
    # the fight is the last the log reads from what was kept
    for candidate in (kept, game):
        found = read_fights_text('\n'.join(candidate))
        if found and _same(found[-1], fight):
            return candidate
    return game


def fight_log_text(fight: LoggedFight) -> str:
    """The fight's log, anonymized, as the file for a test (tools/make_fixture_log.py's kind of log)."""
    kept = [line for line in fight_lines(fight) if line.startswith(('[RECV]', 'REQUEST MATCHMAKER FOR'))]
    return Anonymizer().text('\n'.join(kept) + '\n')


_NAME = re.compile(r"=='(.*?)'==")


def leaks(text: str) -> list:
    """What an anonymized log must not hold, as a list of problems (empty if it is clean): a session ticket or
    PlayFab id, a server address, or a player name that is not Me or PlayerN."""
    problems = [f'{word} found' for word in ('Session Ticket', 'PlayFabID') if word in text]
    if re.search(r'ServerIP:(?!0\.0\.0\.0)\S+', text):
        problems.append('server address found')
    names = set(_NAME.findall(text))
    allowed = {'Me'} | {f'Player{i}' for i in range(1, 100)}
    problems += [f'player name found: {name}' for name in sorted(names - allowed)]
    return problems


def save_fight_log(fight: LoggedFight, path) -> Path:
    """Write the fight's anonymized log, gzipped, to `path`. Raises ValueError if the result holds anything personal
    (nothing is written then)."""
    text = fight_log_text(fight)
    problems = leaks(text)
    if problems:
        raise ValueError('The fight log was not saved: ' + '; '.join(problems))
    path = Path(path)
    with gzip.open(path, 'wt', encoding='utf-8', newline='\n') as f:
        f.write(text)
    return path
