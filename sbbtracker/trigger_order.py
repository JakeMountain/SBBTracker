"""
Checks the combat trigger-order rules of docs/combat-trigger-order.md against real game logs, and finds candidate
rules. The reference says how a fight unfolds in the game; this says how often each rule held in the logs and shows
every counterexample. The command line is tools/trigger_order.py. No Qt here.

A fight's log is cut into steps (fight_replay.read_fights: step 0 is everything before the first attack, step N the
Nth attack and what it set off). Each step's lines become typed Events, in log order:

    attack    a character attacks (card = attacker, targets = [defender])
    damage    a character loses health (card = source, targets = [target], amount)
    death     a character dies
    create    a character appears (a summon; zone 'Char' only)
    update    a character's stats change
    fx        an effect plays (fx = 'LASTBREATH', 'SLAY', 'BUFF', ...; card = source, targets)
    spell     a spell is cast
    remove    a card leaves (a spell or treasure used up)

A Rule's check is a function (events, step index) -> None if the situation it is about didn't occur in the step,
else (held, why). The log shows effects, not the game's trigger queue, so a rule can only be about what is visible
(see the Limits section of the reference).
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from sbbtracker import fight_replay as fr

_FX = re.compile(r'^(?P<fx>\S+) (?P<rest>.*)$')


@dataclass
class Event:
    line: int  # the log's line number (1-based)
    kind: str
    card: str = ''  # the source card's name as the log writes it
    uid: str = ''
    targets: list = field(default_factory=list)  # [(name, uid)]
    fx: str = ''  # FX name without the FX_GENERIC_/FX_UNIQUE_ prefix
    amount: int = 0
    player: str = ''  # the side a created/updated character is on ('Me' / 'Opponent')
    slot: int = -1

    def is_fx(self, *names):
        return self.kind == 'fx' and (not names or self.fx in names)


def _fx_name(raw: str) -> str:
    return re.sub(r'^FX_(GENERIC|UNIQUE)_', '', raw)


def _side(player_ref: str, fight) -> str:
    return fr.LABEL_ME if player_ref == fight.me else fr.LABEL_OPPONENT


def step_events(fight: 'fr.LoggedFight', step_index: int) -> list:
    """The typed events of one step, in log order."""
    out = []
    for line_no, line in fr.raw_log_lines(fight, step_index):
        m = fr._RECV_PREFIX.match(line)
        if not m:
            continue
        kind, text = m.group(1), line[m.end():]
        if kind == 'ActionAttack':
            a = fr._ARROW.match(text)
            if a:
                dst = fr._CARD.match(a['dst'])
                out.append(Event(line_no, 'attack', a['src'], a['suid'], [(dst['name'], dst['uid'])] if dst else []))
        elif kind == 'ActionDealDamage':
            a = fr._ARROW.match(text)
            if a and a['mid'].lstrip('-').isdigit():
                dst = fr._CARD.match(a['dst'])
                out.append(Event(line_no, 'damage', a['src'], a['suid'], [(dst['name'], dst['uid'])] if dst else [],
                                 amount=int(a['mid'])))
        elif kind == 'ActionDeath':
            c = fr._CARD.match(text)
            if c:
                out.append(Event(line_no, 'death', c['name'], c['uid']))
        elif kind in ('ActionCreateCard', 'ActionUpdateCard'):
            c = fr._CARD_LINE.match(text)
            if c and c['zone'] == 'Char':
                out.append(Event(line_no, 'create' if kind == 'ActionCreateCard' else 'update', c['name'], c['uid'],
                                 player=_side(c['player'], fight), slot=int(c['slot'])))
        elif kind == 'ActionRemoveCard':
            c = fr._CARD.match(text)
            if c:
                out.append(Event(line_no, 'remove', c['name'], c['uid']))
        elif kind == 'ActionCastSpell':
            src, _, dst = text.partition(' --> ')
            c = fr._CARD.match(src)
            if c:
                out.append(Event(line_no, 'spell', c['name'], c['uid'], fr._CARD.findall(dst)))
        elif kind == 'ActionPlayFX':
            f = _FX.match(text)
            if f:
                src, _, dst = f['rest'].partition(' --> ')
                c = fr._CARD.match(src)
                if c:
                    out.append(Event(line_no, 'fx', c['name'], c['uid'], fr._CARD.findall(dst), _fx_name(f['fx'])))
    for e in out:  # (which side each event's card is on, 'Me' / 'Opponent'; '' if unknown)
        if not e.player:
            owner = fight.owners.get(e.uid)
            e.player = _side(owner, fight) if owner else ''
    return out


# --- rules ------------------------------------------------------------------------------------------------------

@dataclass
class Rule:
    id: str
    title: str
    check: Callable  # (events, step index) -> None (not applicable) or (held: bool, why: str)
    fixture: bool = True  # whether the CI fixture is expected to uphold it


RULES = []


def rule(id, title, fixture=True):
    def wrap(fn):
        RULES.append(Rule(id, title, fn, fixture))
        return fn
    return wrap


def _lastbreath(events):
    return [e for e in events if e.kind == 'fx' and (e.fx == 'LASTBREATH' or e.fx.endswith('_LASTBREATH'))]


def _is_slay(e):
    return e.kind == 'fx' and e.fx in ('SLAY', 'SLAY_ROYAL')


@rule('TO-001', 'A character dies (Death line) before its own Last Breath plays')
def to_001(events, index):
    lbs = _lastbreath(events)
    if not lbs:
        return None
    for lb in lbs:
        death = next((e for e in events if e.kind == 'death' and e.uid == lb.uid), None)
        if death is None:
            continue  # (a Last Breath of a character that was removed, not killed)
        if death.line > lb.line:
            return False, f'{lb.card} Last Breath (line {lb.line}) before its Death (line {death.line})'
    return True, ''


@rule('TO-002', 'Characters killed by the same attack all die before any Last Breath of that attack plays')
def to_002(events, index):
    # the deaths that follow the attack's damage lines directly, up to the first other event
    damage_seen, deaths = False, []
    for e in events:
        if e.kind == 'damage':
            damage_seen = True
        elif e.kind == 'death' and damage_seen:
            deaths.append(e)
        elif damage_seen and e.kind != 'update' and deaths:
            break
    lbs = _lastbreath(events)
    if len(deaths) < 2 or not lbs:
        return None
    first_lb = min(e.line for e in lbs)
    late = [d for d in deaths if d.line > first_lb]
    return (not late, f'{late[0].card} died (line {late[0].line}) after a Last Breath (line {first_lb})' if late else '')


# Last Breaths whose summon the log names by the same card: Last Breath card -> the card it creates
_LB_SUMMONS = {'BlackCat': 'Cat'}


@rule('TO-003', "A character a Last Breath summons appears after that Last Breath's effect line")
def to_003(events, index):
    seen = False
    for source, made in _LB_SUMMONS.items():
        lbs = [e.line for e in _lastbreath(events) if e.card == source]
        created = [e.line for e in events if e.kind == 'create' and e.card == made]
        if lbs and created:  # (the first one: both sides may have a Black Cat, each with its own Cat)
            seen = True
            if created[0] < lbs[0]:
                return False, f'{made} appeared (line {created[0]}) before the first {source} Last Breath (line {lbs[0]})'
    return (True, '') if seen else None


# What plays after the bonus attack is queued without breaking TO-004: the bonus attack's own before-the-blows effects
# (TO-039) on the bonus attacker, which come before its Attack line and so fall in this step: Rotten Appletree lowering
# it to 1 Health, Oni Tyrant's buff.
_BEFORE_BLOWS_CARDS = {'RottenAppletree', 'OniTyrant'}


def _bonus_attacks_own(e, bonus):
    return e.card in _BEFORE_BLOWS_CARDS and any(t[1] == bonus.uid for t in e.targets)


@rule('TO-004', 'A bonus attack (Attack Extra) is queued after everything else its attack set off, as the last effect of the step')
def to_004(events, index):
    extra = [e for e in events if e.is_fx('ATTACK_EXTRA')]
    if not extra:
        return None
    for x in extra:
        later = [e for e in events if e.line > x.line and e.kind in ('death', 'create', 'damage', 'fx')
                 and not e.is_fx('ATTACK_EXTRA') and not _bonus_attacks_own(e, x)]
        if later:
            return False, f'{later[0].kind} {later[0].card} (line {later[0].line}) after the bonus attack of {x.card}'
    return True, ''


# Before the blows (TO-039), the visible effects on or by the character about to attack, in the order they play
_BEFORE_BLOWS = (
    ('the attacker side\'s "when it attacks" buff (Oni Tyrant)',
     lambda e, uid: e.is_fx('BUFF_PROJECTILE') and e.card == 'OniTyrant' and any(t[1] == uid for t in e.targets)),
    ("the defender's \"when I'm attacked\" (Rotten Appletree)",
     lambda e, uid: e.is_fx('DEBUFF_PROJECTILE') and e.card == 'RottenAppletree' and any(t[1] == uid for t in e.targets)),
    ("Medusa's transform of the defender",
     lambda e, uid: e.is_fx('MEDUSA') and e.uid == uid),
)


@rule('TO-039', "Before the blows: the attacker's side's \"when it attacks\" buffs, then the defender's \"when I'm attacked\", "
                "then Medusa's transform")
def to_039(events, index):
    # The effects come just before the Attack line of the attack they belong to, so a step holds the next attack's.
    # Grouped by the character they are about (the attacker); applicable when two kinds show for one attacker.
    attackers = {t[1] for e in events if e.kind == 'fx' for t in e.targets} | {e.uid for e in events if e.is_fx('MEDUSA')}
    applicable = False
    for uid in attackers:
        firsts = [next((e.line for e in events if e.kind == 'fx' and matches(e, uid)), None)
                  for _, matches in _BEFORE_BLOWS]
        seen = [(line, i) for i, line in enumerate(firsts) if line is not None]
        if len(seen) < 2:
            continue
        applicable = True
        ordered = sorted(seen)
        if [i for _, i in ordered] != sorted(i for _, i in seen):
            (line_a, a), (line_b, b) = next((x, y) for x, y in zip(ordered, ordered[1:]) if x[1] > y[1])
            return False, f'{_BEFORE_BLOWS[b][0]} (line {line_b}) after {_BEFORE_BLOWS[a][0]} (line {line_a})'
    return (True, '') if applicable else None


@rule('TO-005', "The attacker's damage line comes before the defender's (melee), and a ranged attack has no return damage")
def to_005(events, index):
    att = next((e for e in events if e.kind == 'attack'), None)
    if att is None or not att.targets:
        return None
    hits = [e for e in events if e.kind == 'damage' and e.uid == att.uid and e.targets
            and e.targets[0][1] == att.targets[0][1]]
    back = [e for e in events if e.kind == 'damage' and e.uid == att.targets[0][1] and e.targets
            and e.targets[0][1] == att.uid]
    if not hits or not back:
        return None
    return (hits[0].line < back[0].line, f'defender hit (line {back[0].line}) before attacker (line {hits[0].line})')


@rule('TO-006', "A Slay effect plays after the death of the character that was slain")
def to_006(events, index):
    slays = [e for e in events if _is_slay(e)]
    if not slays:
        return None
    for s in slays:
        if not any(e.kind == 'death' and e.line < s.line for e in events):
            return False, f'{s.card} Slay (line {s.line}) with no death before it in the step'
    return True, ''


@rule('TO-007', "Start of brawl: Robin Wood and the Helm of the Ugly Gosling (in either order) play after Ivory Owl, "
                'Heartwood, Lordy and King Arthur, and before the Round Table (step 0)')
def to_007(events, index):
    if index != 0:
        return None
    def acts(e, cards):  # (a card's start-of-brawl effect: not a buff it gives itself later, as a Nutcracker hit)
        return e.kind == 'fx' and e.card in cards and [t[1] for t in e.targets] != [e.uid]
    band = [e for e in events if acts(e, ('RobinWood', 'UglyGoslingHelm'))]
    before = [e for e in events if acts(e, ('IvoryOwl', 'HeartwoodGuardian', 'Lordy', 'KingArthur'))]
    after = [e for e in events if acts(e, ('TheRoundTable',))]
    if not band or not (before or after):
        return None
    late = next((e for e in before if e.line > band[0].line), None)
    if late:
        return False, f'{late.card} (line {late.line}) after {band[0].card} (line {band[0].line})'
    early = next((e for e in after if e.line < band[-1].line), None)
    if early:
        return False, f'{early.card} (line {early.line}) before {band[-1].card} (line {band[-1].line})'
    return True, ''


def _reaction_rule(cards):
    """Death watchers (cards) play before the Last Breaths of the same deaths. A Last Breath of a character that
    also played a Slay in the step is skipped: those play before the watchers (TO-010)."""
    def check(events, index):
        slayers = {e.uid for e in events if _is_slay(e)}
        lbs = [e for e in _lastbreath(events) if e.uid not in slayers]
        reactions = [e for e in events if e.kind == 'fx' and e.card in cards
                     and any(d.kind == 'death' and d.line < e.line for d in events)]
        if not lbs or not reactions:
            return None
        first_lb = min(e.line for e in lbs)
        first = reactions[0]
        return (first.line < first_lb, f'{first.card} reaction (line {first.line}) after a Last Breath (line {first_lb})')
    return check


# "When a character dies" cards, as the log names them
RULES.append(Rule('TO-008', "Water Wraith's and Queen of Hearts' on-death buffs play before the dead characters' Last Breaths",
                  _reaction_rule(('WaterWraith', 'QueenofHearts'))))
RULES.append(Rule('TO-009', "Ancient Sarcophagus's hit plays before the dead characters' Last Breaths",
                  _reaction_rule(('AncientSarcophagus',))))


RULES.append(Rule('TO-012', "Ring of Thunder's buff plays before the dead characters' Last Breaths",
                  _reaction_rule(('RingofThunder',))))


@rule('TO-010', "A character that dies slaying has its Last Breath before the death watchers (Trophy Hunter's slay Last Breaths)")
def to_010(events, index):
    slayers = {e.uid for e in events if _is_slay(e)}
    lbs = [e for e in _lastbreath(events) if e.uid in slayers]
    watchers = [e for e in events if e.kind == 'fx' and e.card in ('AncientSarcophagus', 'WaterWraith', 'QueenofHearts', 'RingofThunder')]
    if not lbs or not watchers:
        return None
    first_w = watchers[0]
    return (lbs[0].line < first_w.line, f'{first_w.card} (line {first_w.line}) before the slayer Last Breath (line {lbs[0].line})')


@rule('TO-011', "When both sides have Last Breaths in one step, the attacker's side plays first (open: see the reference)",
      fixture=False)
def to_011(events, index):
    att = next((e for e in events if e.kind == 'attack'), None)
    lbs = [e for e in _lastbreath(events) if e.player]
    if att is None or not att.player or len({e.player for e in lbs}) < 2:
        return None
    return (lbs[0].player == att.player,
            f"{lbs[0].card} ({lbs[0].player}) Last Breath first (line {lbs[0].line}); the attacker is {att.player}'s")


# --- running them -----------------------------------------------------------------------------------------------

@dataclass
class Result:
    rule: Rule
    applicable: int = 0
    held: int = 0
    violations: list = field(default_factory=list)  # (log name, fight index, step, line, why)
    logs: set = field(default_factory=set)


def check_fights(fights: list, rules=None, results=None) -> dict:
    """{rule id: Result} over every step of every fight."""
    results = results if results is not None else {r.id: Result(r) for r in (rules or RULES)}
    for fight in fights:
        for step in fight.steps:
            events = step_events(fight, step.index)
            for res in results.values():
                outcome = res.rule.check(events, step.index)
                if outcome is None:
                    continue
                res.applicable += 1
                res.logs.add(fight.log)
                if outcome[0]:
                    res.held += 1
                else:
                    res.violations.append((fight.log, fight.index, step.index, step.line, outcome[1]))
    return results


def confidence(res: Result) -> str:
    if res.applicable == 0:
        return 'hypothesis'
    return 'violated' if res.violations else 'confirmed' if res.applicable >= 5 else 'likely'


def evidence_line(res: Result) -> str:
    return f'held {res.held}/{res.applicable} steps' + (f'; counterexamples: {len(res.violations)}'
                                                         if res.violations else '; counterexamples: none')


# --- discovery --------------------------------------------------------------------------------------------------

def discover(fights: list, min_steps: int = 3) -> dict:
    """For every pair of trigger sources seen in one step, how often the first (alphabetically) came first:
    {(a, b): [a first, b first]}. A source is 'Card:fx', 'Card:death' or 'Card:appears'. Only each source's first
    appearance in a step counts, so a card that plays twice isn't counted twice."""
    pairs = defaultdict(lambda: [0, 0])
    for fight in fights:
        for step in fight.steps:
            first = {}
            for e in step_events(fight, step.index):
                if e.kind == 'fx':
                    key = f'{e.card}:{e.fx}'
                elif e.kind == 'death':
                    key = f'{e.card}:death'
                elif e.kind == 'create':
                    key = f'{e.card}:appears'
                else:
                    continue
                first.setdefault(key, e.line)
            keys = sorted(first, key=first.get)
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    lo, hi = sorted((a, b))
                    pairs[(lo, hi)][0 if a == lo else 1] += 1
    return {k: v for k, v in pairs.items() if sum(v) >= min_steps}


# --- the reference ----------------------------------------------------------------------------------------------

_SECTION = re.compile(r'^### (TO-\d+)\b')


def update_doc(text: str, results: dict) -> str:
    """The reference's Evidence lines refreshed from the results (rules without a validator are left as they are)."""
    out, current = [], None
    for line in text.splitlines():
        m = _SECTION.match(line)
        if m:
            current = results.get(m.group(1))
        elif current is not None and line.startswith('Evidence:'):
            line = f'Evidence:    {evidence_line(current)} (validator, {len(current.logs)} log(s))'
        out.append(line)
    return '\n'.join(out) + ('\n' if text.endswith('\n') else '')
