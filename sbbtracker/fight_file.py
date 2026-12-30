"""
The `.sbbfight` file: one fight, to share with other players or to attach to a bug report. No Qt.

Gzipped JSON, at most MAX_BYTES, format version 1:

    format          1
    tracker         the tracker's version that made it (and "simulator": the simulator's)
    title, note     the sharer's, optional; "name": their display name, only when they chose to show it
    fight           round, mode, heroes ({"Me": hero id, "Opponent": hero id}), result, damage
    log             the fight's log lines, anonymized (fight_share.fight_log_text): any tracker can replay it again
                    with its own simulator ("Re-run with my simulator")
    steps           what was worked out when it was shared: both sides' steps with their boards, events and
                    differences (fight_replay.DetailedReplay as plain data), so a viewer needn't run the simulator.
                    Each step also has its "beats" (added within format 1; a file without them shows each step as
                    one beat).
                    Left out when the file would be too big otherwise.

Nothing in it names a player (the log has Me and PlayerN), holds an account id, a server address or a session ticket
(fight_share.leaks), unless the sharer chose to put their name on it.
Unknown keys are ignored when reading, so later versions can add to this format.
"""
import gzip
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from sbbtracker import fight_replay as fr, fight_share, version

FORMAT = 1
SUFFIX = '.sbbfight'
MAX_BYTES = 256 * 1024
MAX_UNPACKED = 16 * 1024 * 1024  # (a gzip can hold far more than it weighs)

_ACCOUNT = re.compile(r'\b[0-9A-Fa-f]{32}\b')


class FightFileError(Exception):
    """A fight file that can't be written or opened; the message says why, for the user."""


@dataclass
class SharedFight:
    fight: fr.LoggedFight  # the fight, read from the file's log
    detail: Optional[fr.DetailedReplay]  # as worked out when it was shared, None if the file has no steps
    title: str = ''
    note: str = ''
    name: str = ''
    meta: dict = field(default_factory=dict)  # the file's "fight" section: round, mode, heroes, result, damage
    tracker: str = ''
    simulator: str = ''


# --- the steps as plain data ---------------------------------------------------------------------------------------

def _key(value):
    return tuple(value) if value is not None else None


def _side_to_dict(side: Optional[fr.SideStep]):
    return asdict(side) if side else None


def _side_from_dict(data) -> Optional[fr.SideStep]:
    if not data:
        return None
    return fr.SideStep(data['index'], list(data['events']),
                       {p: [fr.CharView(**c) for c in chars] for p, chars in data['board'].items()},
                       tuple(_key(k) for k in data['attack']) if data.get('attack') else None,
                       [_key(k) for k in data.get('summons', [])], [_key(k) for k in data.get('deaths', [])],
                       data.get('caption', ''), data.get('beat'), data.get('source', ''),
                       [(_key(k), amount) for k, amount in data.get('damage', [])], bool(data.get('ranged')))


def _differences_to_list(differences: dict) -> list:
    return [[list(k), aspects] for k, aspects in differences.items()]


def _differences_from_list(data) -> dict:
    return {_key(k): list(aspects) for k, aspects in data}


def detail_to_dict(detail: fr.DetailedReplay) -> dict:
    replay = asdict(detail.replay)
    if not replay['old_rules']:
        del replay['old_rules']  # (a tracker from before them reads the file)
    return {'players': {p: asdict(v) for p, v in detail.players.items()},
            'steps': [{'index': s.index, 'log': _side_to_dict(s.log), 'sim': _side_to_dict(s.sim),
                       'differences': _differences_to_list(s.differences),
                       'beats': [{'kind': b.kind, 'log': _side_to_dict(b.log), 'sim': _side_to_dict(b.sim),
                                  'differences': _differences_to_list(b.differences)} for b in s.beats]}
                      for s in detail.steps],
            'log_steps': detail.log_steps, 'sim_steps': detail.sim_steps, 'replay': replay}


def detail_from_dict(data: dict, fight: fr.LoggedFight) -> fr.DetailedReplay:
    players = {}
    for p, v in data['players'].items():
        players[p] = fr.PlayerView(**{**v, 'start': [fr.CharView(**c) for c in v['start']]})
    # (a file from before beats has none: each step is then one beat, see DetailedReplay.beats)
    steps = [fr.DetailedStep(s['index'], _side_from_dict(s['log']), _side_from_dict(s['sim']),
                             _differences_from_list(s['differences']),
                             [fr.DetailedBeat(b['kind'], _side_from_dict(b['log']), _side_from_dict(b['sim']),
                                              _differences_from_list(b['differences'])) for b in s.get('beats', [])])
             for s in data['steps']]
    replay = dict(data['replay'])
    for name in ('divergence', 'damage_note'):
        if replay.get(name):
            replay[name] = fr.Divergence(**replay[name])
    return fr.DetailedReplay(fight, fr.Replay(**replay), players, steps, data['log_steps'], data['sim_steps'])


# --- writing ---------------------------------------------------------------------------------------------------------

def simulator_version() -> str:
    return fight_share.simulator_version()


def _renumber_accounts(text: str) -> str:
    """The log's account ids (hashed by the anonymizer, still the same for the same account in every game) become
    1, 2, ... in the order they appear: players stay apart, and nothing links the file to an account."""
    numbers = {}

    def number(match):
        return f'{numbers.setdefault(match.group(0).upper(), len(numbers) + 1):032X}'
    return _ACCOUNT.sub(number, text)


def build(fight: fr.LoggedFight, title: str = '', note: str = '', name: str = '', mode: str = '') -> bytes:
    """The bytes of a .sbbfight file for a fight read from a log. `name` is the sharer's display name, to be shown
    only if they chose to. Raises FightFileError if it would hold anything personal, or is too big even without the
    worked-out steps."""
    text = _renumber_accounts(fight_share.fight_log_text(fight))
    problems = fight_share.leaks(text)
    if problems:
        raise FightFileError('The fight was not saved: ' + '; '.join(problems))
    anonymous = fr.read_fights_text(text)[-1]  # (replayed as shared, so the steps hold no names either)
    detail = fr.detail_replay(anonymous)
    labels = {p: v.label for p, v in detail.players.items()}
    body = {'format': FORMAT, 'tracker': version.__version__, 'simulator': simulator_version(),
            'title': title.strip(), 'note': note.strip(), 'name': name.strip(),
            'fight': {'round': fight.round, 'mode': mode, 'result': fight.result, 'damage': fight.damage,
                      'heroes': {labels[p]: v.hero for p, v in detail.players.items()}},
            'log': text}
    for with_steps in (True, False):
        if with_steps:
            body['steps'] = detail_to_dict(detail)
        else:
            body.pop('steps', None)
        raw = json.dumps(body, separators=(',', ':'), ensure_ascii=False)
        if any(int(found, 16) >= 1000 for found in _ACCOUNT.findall(raw)) or 'Session Ticket' in raw:  # (see above)
            raise FightFileError('The fight was not saved: it holds an account id or session ticket')
        packed = gzip.compress(raw.encode('utf-8'), mtime=0)
        if len(packed) <= MAX_BYTES:
            return packed
    raise FightFileError(f'The fight is too big to share ({len(packed) // 1024} KB; the most is {MAX_BYTES // 1024} KB)')


def write(fight: fr.LoggedFight, path, **kwargs) -> Path:
    """Write the fight's .sbbfight file (see build) to `path`."""
    data = build(fight, **kwargs)
    path = Path(path)
    temp = path.with_name(path.name + '.tmp')
    temp.write_bytes(data)
    temp.replace(path)
    return path


# --- a second launch handing a file to the running tracker ------------------------------------------------------------

def request_open(path, folder: Path = None):
    """Ask the running tracker to open a .sbbfight (the installer makes the double-click start another tracker, which
    hands the file over and quits)."""
    from sbbtracker import paths
    (folder or paths.sbbtracker_folder).joinpath('open-fight.txt').write_text(str(path), encoding='utf-8')


def take_open_request(folder: Path = None) -> Optional[str]:
    """The file the last request_open asked for (once), or None."""
    from sbbtracker import paths
    request = (folder or paths.sbbtracker_folder).joinpath('open-fight.txt')
    try:
        text = request.read_text(encoding='utf-8').strip()
        request.unlink()
    except OSError:
        return None
    return text or None


# --- reading -----------------------------------------------------------------------------------------------------------

def read(source) -> SharedFight:
    """Open a .sbbfight file (a path, or its bytes). Raises FightFileError, with a reason a person can read, for
    anything that isn't a fight file this tracker can open."""
    try:
        data = source if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    except OSError as e:
        raise FightFileError(f"Couldn't read the file: {e.strerror or e}")
    if len(data) > MAX_BYTES:
        raise FightFileError(f'This file is too big to be a shared fight (more than {MAX_BYTES // 1024} KB).')
    try:
        with gzip.GzipFile(fileobj=__import__('io').BytesIO(data)) as f:
            raw = f.read(MAX_UNPACKED + 1)
        if len(raw) > MAX_UNPACKED:
            raise FightFileError('This file is too big to be a shared fight.')
        body = json.loads(raw.decode('utf-8'))
    except FightFileError:
        raise
    except Exception:
        raise FightFileError("This isn't a shared fight (it can't be unpacked).")
    if not isinstance(body, dict) or not isinstance(body.get('format'), int):
        raise FightFileError("This isn't a shared fight (it has no format version).")
    if body['format'] > FORMAT:
        raise FightFileError(f"This fight was shared by a newer SBBTracker (file format {body['format']}; this "
                             f"version reads up to {FORMAT}). Update the tracker to open it.")
    if body['format'] < 1:
        raise FightFileError("This fight file is from a test version of SBBTracker that this one can't open.")
    log = body.get('log')
    if not isinstance(log, str) or not log:
        raise FightFileError("This shared fight holds no log lines, so it can't be replayed.")
    fights = fr.read_fights_text(log, 'shared fight')
    if not fights:
        raise FightFileError("This shared fight's log holds no fight.")
    fight = fights[-1]
    detail = None
    if isinstance(body.get('steps'), dict):
        try:
            detail = detail_from_dict(body['steps'], fight)
        except Exception:  # (steps from another version of the format: the fight can still be replayed from its log)
            detail = None
    return SharedFight(fight, detail, str(body.get('title') or ''), str(body.get('note') or ''),
                       str(body.get('name') or ''), dict(body.get('fight') or {}), str(body.get('tracker') or ''),
                       str(body.get('simulator') or ''))
