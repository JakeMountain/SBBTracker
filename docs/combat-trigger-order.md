# Combat trigger order

How a Storybook Brawl fight unfolds, in the order the game does it. **Read this before changing combat code in the
simulator.** The reference is the source of truth: fix the simulator to match it, never the reverse. Every simulator
fix starts by adding or updating its rule here.

- Evidence comes from real game logs (client 0.74.16). `Evidence:` lines that cite the validator are written by
  `tools/trigger_order.py --update-doc`: don't edit them by hand. A rule with a `Validator` is checked against logs
  (and, on the fixture log, in CI). One without is `likely` or `hypothesis` and says where it comes from.
- The spec and how to extend this: [docs/specs/trigger-order.md](specs/trigger-order.md).
- A *step* is the fight replay's: step 0 is everything before the first attack, step N the Nth attack and everything
  it set off.

**Confidence:** *confirmed* = at least 5 independent cases, no counterexample; *likely* = 1-4 cases; *hypothesis* = no
log case yet (card text or player knowledge); *violated* = a counterexample exists, see the rule.
**Simulator:** `matches`, `breaks` (with the test that shows it) or `not checked`.

## Limits

- The log shows effects (FX, card updates, damage, deaths), not the game's trigger queue. A trigger with no visible
  effect, or an aura recomputing, leaves no line, so rules about those can only be *likely* or *hypothesis*.
- Rare cards appear in few logs. More logs: the tracker's saved logs, players' shared logs
  (`tools/fetch_shared_logs.py`).
- A game update can change combat: re-run the validator then and record the client version here.

## 1. Start of brawl

### TO-007  Robin Wood buffs before the Helm of the Ugly Gosling plays
Rule:        In step 0 Robin Wood's effects play before the Helm's. Lightning Dragon's attack comes after spells,
             treasures and Robin Wood.
Applies to:  start of brawl
Evidence:    held 2/2 steps; counterexamples: none (validator, 2 log(s))
Confidence:  likely
Validator:   TO-007
Simulator:   matches (SBBBattleSim#9: priorities 50 Robin Wood, 45 Helm, -5 Lightning Dragon)

### TO-020  Other start-of-brawl effects
Rule:        Wand of Weirding casts a spell twice, three times with a Mimic. Forking Rod does the same for a spell
             that costs 2 or less, discounts included (a dearer spell cast twice shows it was discounted). Helm of the Ugly Gosling ties are random.
Applies to:  start of brawl
Evidence:    played games (SBBBattleSim#10, #11; Forking Rod: an opponent's Lightning Bolt hit twice); no validator
Confidence:  likely
Validator:   none
Simulator:   matches

## 2. One attack

### TO-005  The attacker's damage line comes first, then the defender's; a ranged attack takes none back
Rule:        `DealDamage` of the attacker's hit precedes the defender's; a ranged attacker has no return hit.
Evidence:    held 1044/1044 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-005
Simulator:   matches

### TO-004  A bonus attack (Court Wizard, Lightning Dragon) is the last effect of the step
Rule:        `FX_GENERIC_ATTACK_EXTRA` plays after everything the attack set off; the bonus attack is the next step.
Applies to:  every bonus attack. Exception: Rotten Appletree's effect still plays after it (card-specific).
Evidence:    held 101/101 steps; counterexamples: none (validator, 5 log(s))
Confidence:  confirmed
Validator:   TO-004
Simulator:   matches (SBBBattleSim#9)

### TO-006  Slay plays after the death of the slain character
Rule:        A `SLAY` / `SLAY_ROYAL` effect comes after a `Death` in the same step.
Evidence:    held 205/205 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-006
Simulator:   matches

## 3. Death resolution

Characters that die at the same moment (both fighters of an attack, the targets of one effect) resolve like this:

1. They all leave the board, and their auras and supports end (TO-002).
2. An attack's slay plays (TO-006). Exception, TO-010: a character that died slaying (Trophy Hunter) has its
   Last Breath here, while the dead still hold their slots.
3. The cards watching for deaths play, each with everything it sets off, nested deaths and their Last Breaths
   included: Ancient Sarcophagus, Queen of Hearts, Water Wraith, Ring of Thunder (TO-008, TO-009, TO-012).
4. The dead characters' Last Breaths (TO-001), each followed by what it summons (TO-003).

Also, from SBBBattleSim#12 (143 death steps in the saved logs; no validator for these): Phoenix Feather, Charon and
Coin of Charon come first; Mordred and Time Flies come after the Last Breaths (Good Boy's excepted, TO-022); at equal priority watchers come before
Last Breaths; a dead character keeps the stats it died with. Last Breath order between characters: the first
player's characters go first, and within one side the highest slot goes first. Both are *likely*: see below.

### TO-001  A character's Death line comes before its own Last Breath
Rule:        `Death` of a character, then its `LASTBREATH` effect.
Evidence:    held 171/171 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-001
Simulator:   matches

### TO-002  Everything killed by the same attack dies before any Last Breath plays
Rule:        All `Death` lines that directly follow the attack's damage precede the first `LASTBREATH`.
Evidence:    held 83/83 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-002
Simulator:   matches (SBBBattleSim#12, `action.die_together`)

### TO-008  Water Wraith's and Queen of Hearts' on-death buffs play before the dead characters' Last Breaths
Rule:        An on-death `BUFF` from these cards comes before the first `LASTBREATH` of the step (not counting
             Last Breaths of characters that died slaying, TO-010).
Evidence:    held 29/29 steps; counterexamples: none (validator, 4 log(s))
Confidence:  confirmed
Validator:   TO-008
Simulator:   matches (SBBBattleSim#12)

### TO-009  Ancient Sarcophagus's hit plays before the dead characters' Last Breaths
Rule:        As TO-008. The one early counterexample was Princess Peep dying while slaying (TO-010).
Evidence:    held 25/25 steps; counterexamples: none (validator, 1 log(s))
Confidence:  confirmed
Validator:   TO-009
Simulator:   matches (SBBBattleSim#12)

### TO-012  Ring of Thunder's buff plays before the dead characters' Last Breaths
Rule:        As TO-008, for Ring of Thunder's `BUFF` effects.
Evidence:    held 23/23 steps; counterexamples: none (validator, 4 log(s))
Confidence:  confirmed
Validator:   TO-012
Simulator:   matches (SBBBattleSim#12)

### TO-010  A character that dies slaying has its Last Breath before the death watchers
Rule:        When a character plays a `SLAY` effect and has a Last Breath in the same step, that Last Breath comes
             before Sarcophagus, Water Wraith, Queen of Hearts and Ring of Thunder.
Applies to:  Trophy Hunter's slay Last Breaths (Princess Peep, for one)
Evidence:    held 1/1 steps; counterexamples: none (validator, 1 log(s))
Confidence:  likely
Validator:   TO-010
Simulator:   matches (SBBBattleSim#12: a Peep that died slaying put her slay Sheep around her slot, then her Last
             Breath's Sheep into it)

### TO-011  With Last Breaths on both sides, the attacker's side plays first (open)
Rule:        The first `LASTBREATH` of the step is the attacker's side's. Not established: see "Still to settle".
Evidence:    held 5/6 steps; counterexamples: 1 (validator, 3 log(s))
Confidence:  likely
Validator:   TO-011
Simulator:   not checked (it plays the first player's characters first)

### TO-003  What a Last Breath summons appears after the Last Breath's effect line
Rule:        `LASTBREATH` of Black Cat, then `Cat` is created. (Only Black Cat is checked: other summoners' lines
             name the token and vary.)
Evidence:    held 56/56 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-003
Simulator:   matches

### TO-022  Good Boy's Last Breath comes after Time Flies
Rule:        When Good Boy's death brings a Time Flies out of the hand, it arrives first and gets Good Boy's buff.
             (A Black Cat's Cat, by contrast, takes the slot before Time Flies comes out.)
Evidence:    one played fight (round 12, 2026-12-09); no validator
Confidence:  likely
Validator:   none
Simulator:   matches (with a Time Flies in hand, Good Boy's Last Breath has priority -25, after its -20)

### Still to settle
- Where Good Boy's Last Breath falls among other Last Breaths when a Time Flies is in hand (the simulator: last).
- **Order between Last Breaths of different sides.** SBBBattleSim#12 chose first player first, highest slot first
  within a side, from two logged cases. The validator now reads sides (TO-011): with Last Breaths on both sides in
  one step, the attacker's side played first in all but one step (5 of 6, one step being in two logs). The
  exception is a Friendly Spirit (the attacker, Opponent) dying against a Princess Peep (Me): Peep's Last Breath
  and its Sheep came first. Candidate explanations to test with more logs: the slot of each dead character, or the
  Last Breath's own priority. Until then the simulator's rule is unproven for this case.
- Whether a summon fills a slot freed by a simultaneous death before another Last Breath plays.

## 4. Summons and transforms

### TO-021  Where a summon appears
Rule:        The slot is the first empty one in this order, by the starting slot:
             1: 1 2 3 4 5 6 7; 2: 2 3 4 1 5 6 7; 3: 3 4 2 1 5 6 7; 4: 4 3 2 1 5 6 7;
             5: 5 6 7 2 1 3 4; 6: 6 7 5 3 2 1 4; 7: 7 6 5 4 3 1 2.
Evidence:    the simulator's table (`utils.get_spawn_positions`) replays 101 logged fights with no "summons"
             divergence; no validator
Confidence:  likely
Validator:   none (to do: compare each `CreateCard` slot with the dead character's slot and the free slots)
Simulator:   matches (same table)

Established by fight replay (SBBBattleSim#12): Three of Swords gives +3 Attack to every character, summons and
transforms included; Shoulder Faeries copy the strongest Evil's Attack and keep the Wombats' buff; The Great Pumpkin
summons itself first, then the other dead in the order they died (when there is no room for all, the highest levels;
from one fight, *hypothesis*); a character summoned into the back row gets no Banner of Command support.

## 5. Buffs and auras

- The slay Riverwish Mermaid gives plays once per copy Empress Pea holds; its stats are not doubled again as a
  support buff.
- Jormungand gains once for its own slay, Bad Moon on it or not ("another one of your characters").
- Empress Pea gets a support's effects twice (three times if golden), its abilities included: with a golden Baba Yaga
  behind her, one kill played her slays 5 times. One played fight; no validator.
- Reduplicator copies a Tweedle Dum with the stats Tweedle Dee gave it. One played fight; no validator.
- A Polywoggle's new character keeps only what Polywoggle itself had gained: a 4/4 under Cloak of the Assassin became
  a 4/8 Riverwish Mermaid, without the Cloak's +3/+3 (it has no Slay). One played fight; no validator.
- A Southern Siren's copy has none of what the slain character's side lent it (auras and supports; Crown of Atlas's
  +1/+1 and Good): an opponent's Sheep, 8/8 under the Crown, was copied as 7/7. One played fight; no validator.
- Burn Beard reacts to gains only, not losses (SBBBattleSim#10). Played games; no validator.
- The simulator separates permanent from this-fight buffs (`temp` actions); the log shows only the new stats.

## 6. Random choices

- Helm of the Ugly Gosling ties: random.
- Pigomorph's target: random ("a random enemy"). The log names the pick as the source of its `FX_UNIQUE_PIGOMORPH`
  line, which is how the replay steers it.
- Toil and Trouble's two targets: random. The log names both on its one `FX_UNIQUE_TOILANDTROUBLE` line, which is how
  the replay steers them.
- The Great Pumpkin's picks: see section 4.
- Everything else the replay can't match to the log is listed per fight as "left to chance".

## 7. End of fight

Damage to the loser is the winner's hero level plus 1 per character (3 if golden); a draw deals none. The last fight of
a game has a result line too (`ActionBrawlComplete`, checked 2026-12-08).

## 8. Card-specific exceptions

| Card | Rule it bends | Detail |
|---|---|---|
| Rotten Appletree | TO-004 | its effect plays after the bonus attack is queued (2 steps) |
| Princess Peep (and any Trophy Hunter slay Last Breath) | TO-008, TO-009 | Last Breath before the watchers: TO-010 |

## Finding more rules

`tools/trigger_order.py LOG... --discover --min 5` lists every pair of sources (a card's effect, a death, an arrival)
that shared steps and whether they always came in one order. A pair that always does is a candidate rule; one that
comes in both orders depends on something else. Turn a candidate into a rule with a `@rule` in
`sbbtracker/trigger_order.py` and a section here, then `--update-doc`.
