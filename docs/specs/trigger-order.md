# Spec: a combat trigger-order reference, checked against real logs

Status: implemented (spec written 2026-12-08). The [reference](../combat-trigger-order.md) and
`tools/trigger_order.py` are in the repo; the reference records where each rule stands today.

## Why

Most of the simulator's remaining mistakes aren't wrong numbers on a card. They are things happening in the wrong
order:
- a Last Breath before an on-death trigger;
- a summon before a simultaneous death frees its slot;
- an aura missing from a character that arrived mid-fight.

Each fix so far was found one fight at a time in Fight Replay. The game's actual ordering is written down nowhere, so
whoever fixes the simulator (usually Claude) rediscovers it each time and can break one ordering while fixing another.

## Goal

Two deliverables:

1. **`docs/combat-trigger-order.md`: the reference.** It describes exactly how a Storybook Brawl fight unfolds, in
   the order the game does it. Every rule in it is backed by log evidence and says whether the simulator follows it.
   It is written for Claude (and other contributors) to read before touching combat code: precise, structured for
   lookup, no prose padding.
2. **`tools/trigger_order.py`: the validator.** It checks every rule in the reference against real game logs and
   reports, per rule, how often it held and every counterexample. A rule nobody can check is marked as such.

The reference is the source of truth for combat order. The simulator is fixed to match it, never the other way
round.

## What the reference covers

In fight order:

1. **Start of brawl:** the order of hero powers, treasures, spells and start-of-brawl characters.
   - Known: Robin Wood comes before Helm of the Ugly Gosling.
   - Known: Lightning Dragon's attack comes after spells and treasures.
   - Wand of Weirding casts a spell twice, three times with a Mimic.
   - Also: who attacks first, and ties.
2. **One attack, step by step:**
   1. Choosing the attacker and the target, including ranged attackers, flying and taunt-like effects.
   2. "On attack" triggers. Attacker buffs (Spear of Achilles, Oni Tyrant) come before defender reactions.
      Jake's example: Rotten Appletree triggers after them.
   3. "On defend" triggers.
   4. Damage, dealt simultaneously.
   5. Damage-taken triggers (Trojan Donkey).
   6. Death resolution (item 3 below).
   7. Slay.
   8. Bonus attacks: Court Wizard's waits until everything the attack set off has played out.
3. **Death resolution:** the rule being established now:
   1. Everything that died together leaves the board.
   2. "When a character dies" triggers of other cards and treasures (Ancient Sarcophagus, Queen of Hearts, Water
      Wraith), with their consequences.
   3. The dead characters' Last Breaths, in a defined order.
   4. Their summons fill the freed slots.
   - Still to settle: the order between several Last Breaths (side, slot, attacker or defender).
4. **Summons and transforms:**
   - The slot preference order per starting slot (today's table in `utils.get_spawn_positions`, to be checked).
   - Auras applied to new characters (Three of Swords).
   - On-summon triggers.
   - Effects that read the board *as it is on arrival* (Shoulder Faeries).
5. **Buffs and auras:**
   - permanent vs this-fight buffs;
   - when auras are recomputed;
   - "gains" vs "losses" (Burn Beard reacts to gains only).
6. **Random choices:** which choices are random and which follow a rule:
   - Helm of the Ugly Gosling ties: random.
   - Pigomorph's target: under investigation.
   - Great Pumpkin's picks: under investigation.

   This matters twice: for the simulator's odds, and for steering the replay.
7. **End of fight:** damage to the loser, draws, the last fight of the game.
8. **Card-specific exceptions:** one entry per card that breaks the general order, pointing to its rule.

## Rule format

Every rule has a fixed shape, so it can be found, checked and cited:

```
### TO-0xx  Last Breaths resolve after other cards' on-death triggers
Rule:        When characters die, other cards' "when a character dies" triggers (and what they cause) resolve before
             the dead characters' Last Breaths.
Applies to:  every death; exceptions: (none known)
Evidence:    held 41/41 (saved log 2026-12-07, Player.log, fixture); counterexamples: none
             e.g. Player-2026-12-07 #47 step 4: Empress Pea's Last Breath after Ancient Sarcophagus kills Sporko
Confidence:  confirmed | likely (few cases) | hypothesis (no log evidence yet)
Validator:   check_last_breath_after_on_death
Simulator:   matches since SBBBattleSim#12 (tests/interactions/test_death_order.py)
```

**Confidence:**
- *confirmed* needs at least 5 independent cases with no counterexample;
- *likely* means 1–4 cases;
- *hypothesis* means there are no cases yet (from card text or player knowledge), and it says so.

Evidence quotes are anonymized, with Me and Opponent in place of names.

## The validator

- **Input:**
  - the fixture log (anonymized, used in CI);
  - Jake's saved logs (`%APPDATA%\SBBTracker\saved-logs`) and the per-game `matches\*.log.gz`;
  - optionally, shared logs from players (`tools/fetch_shared_logs.py`).

  Real logs never leave the machine.
- **Parsing:** reuse `fight_replay`'s reader, which already splits a fight into steps with the log's lines. Add a
  finer event stream: each `[RECV]` line as a typed event, with its source card, target(s), kind (attack, damage,
  death, summon, FX, update, spell, remove) and position in the step.
- **Rules as checks:** each rule is a small predicate over a step's events. For example: "in any step with a death
  and an on-death FX, the on-death FX comes before every LASTBREATH FX of the same step". Each check reports
  `applicable` (the situation occurred), `held`, and `violated` (with fight and line).
- **Discovery mode:** for every pair of trigger sources that appear in the same step, record which came first, across
  all logs. A pair that always comes in the same order is a candidate rule. A pair that comes in both orders means
  the order depends on something else (slot, side, timing), which is worth a closer look.
- **Output:**
  - a table per rule: applicable / held / violated;
  - for each violation, the fight and the log line;
  - with `--update-doc`, the Evidence lines in the reference are refreshed, so the numbers there are never stale.
- **CI:** the validator runs on the fixture in the tracker's tests. Any rule the fixture can check must hold, so a
  rule change or parser change that breaks one fails the build.
- **Link to Fight Replay:** when a replayed fight diverges, the replay names the rule involved where it can. The
  "Possible culprits" line becomes "breaks TO-012".

## How to build it

1. **Event stream and validator skeleton**, with three or four rules already known to hold, to prove the pipeline:
   - the start-of-brawl order;
   - Court Wizard's bonus attack after death triggers;
   - Last Breath after on-death triggers.
2. **Discovery run** over every available log. Turn consistent pairs into candidate rules, and list conflicting pairs
   for investigation.
3. **Seed the reference** from what this project has already established (the history is in SBBBattleSim PRs #9–#12
   and the tracker's simulator PRs):
   - Papa Bear's stats;
   - Court Wizard;
   - start-of-brawl priorities;
   - Helm ties;
   - Wand of Weirding (and the Mimic);
   - Burn Beard;
   - Trojan Donkey summons;
   - simultaneous deaths;
   - Last Breath order;
   - Three of Swords on summons;
   - Shoulder Faeries on arrival;
   - Jake's Rotten Appletree example.

   Each gets the rule format, evidence from the validator, and its simulator status.
4. **Check the simulator against the reference:** list every rule the simulator breaks, each with a failing test, and
   fix them one at a time (no fight that replays cleanly today may regress).
5. **Keep it current:** every later simulator fix starts by adding or updating its rule here. CONTRIBUTING's simulator
   section says so.

## Limits to state in the reference

- **Gaps in the log.** It shows the effects (FX, card updates, damage, deaths), not the game's internal trigger
  queue. Some triggers leave no line (an aura recomputing, a trigger with no effect). Rules about those can only be
  *likely* or *hypothesis*, and are marked so.
- **Coverage.** Rare cards appear in few logs. More logs come from Jake's games (saved automatically from 4.22 on)
  and from players who share theirs.
- **Game updates.** The revived game is on client 0.74.16. If an update changes combat, the reference records the
  version each rule was checked against.

## Done when

- The reference covers all 8 sections, and every rule has its evidence numbers from the validator.
- The validator runs on the fixture in CI.
- Every simulator mismatch is either fixed or listed with its rule.
- CONTRIBUTING points to the reference, and a fresh Claude session asked to fix a combat bug reads it first.
