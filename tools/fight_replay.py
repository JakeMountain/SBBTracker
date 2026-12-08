"""
Replay real fights from game logs through the simulator, step by step, and report where the simulator first does
something different from what the log shows: the step (0 = before the first attack, N = the Nth attack), what
differs (attack, summons, deaths, damage, stats or the result), the cards involved, and the cards the log shows acting
on them then. Fights that agree all the way are "clean". How it works: sbbtracker/fight_replay.py.

    venv/Scripts/python tools/fight_replay.py tests/fixtures/logs/ranked-2games.log.gz
    venv/Scripts/python tools/fight_replay.py "%USERPROFILE%/AppData/LocalLow/Good Luck Games/Storybook Brawl/Player-prev.log" --json out.json

--fight LOG_INDEX shows one fight in full: the log's steps next to the simulator's. Logs stay on your machine: never
commit them (anonymize one with make_fixture_log.py).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sbbtracker import fight_replay as fr  # noqa: E402


def print_fight(replay, log_fight):
    print(f'{replay.log} fight {replay.index} (round {replay.round}): {replay.status} {replay.reason}')
    d = replay.divergence
    if d:
        print(f'  first divergence: step {d.step} {d.aspect} (log line {d.line})')
        print(f'    logged:    {d.logged}')
        print(f'    simulated: {d.simulated}')
        print(f'    cards: {[fr.card_name(c) for c in d.cards]}  acting on them: {[fr.card_name(c) for c in d.causes]}')
        for aspect, (logged, simulated) in d.also.items():
            print(f'    also {aspect}: logged {logged}, simulated {simulated}')
    print(f'  random choices steered to the log: {replay.steered}; left to chance: {replay.unsteered} '
          f'{replay.unsteered_at or ""}')
    for step in log_fight.steps:
        attack = ' -> '.join(fr._describe(k) or '?' for k in step.attack) if step.attack else '(start)'
        print(f'  step {step.index:2} line {step.line}: {attack}')
        for aspect in ('summons', 'deaths'):
            if getattr(step, aspect):
                print(f'      {aspect}: {[fr._describe(k) for k in getattr(step, aspect)]}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='+')
    ap.add_argument('--json', type=Path, help="write every fight's replay here")
    ap.add_argument('--tries', type=int, default=5, help="replays per fight with different seeds for the random "
                                                          "choices that can't be steered to the log")
    ap.add_argument('--fight', type=int, help="show this fight (its index in the log) in full")
    ap.add_argument('--top', type=int, default=15)
    a = ap.parse_args()
    replays = []
    for log in a.logs:
        fights = fr.read_fights(log)
        for fight in fights:
            if a.fight is not None and fight.index != a.fight:
                continue
            replay = fr.replay_fight(fight, tries=a.tries)
            replays.append(replay)
            if a.fight is not None:
                print_fight(replay, fight)
                continue
            d = replay.divergence
            where = f'step {d.step}/{replay.steps} {d.aspect}: {", ".join(fr.card_name(c) for c in d.cards[:4])}' \
                if d else replay.reason
            print(f'{Path(log).name[:16]:16} #{fight.index:<3} r{fight.round:<2} {replay.status:8} {where}', flush=True)
    s = fr.summarize(replays, a.top)
    print(f"\n{s['fights']} fights: {s['clean']} replay cleanly, {s['diverged']} diverge, {s['skipped']} skipped "
          f"{s['skip_reasons'] or ''}")
    print('first divergence by aspect:', s['aspects'])
    print(f"fights where only the damage differs somewhere before that (not counted): {s['damage_notes']}")
    print('cards most often at the first divergence (fights):')
    for card, n in s['cards']:
        print(f'  {n:4}  {fr.card_name(card)} ({card})')
    print('cards the log shows acting on them then (fights):')
    for card, n in s['causes']:
        print(f'  {n:4}  {fr.card_name(card)} ({card})')
    if a.json:
        a.json.write_text(json.dumps(dict(summary=s, fights=[r.to_dict() for r in replays]), indent=1, default=str))


if __name__ == '__main__':
    main()
