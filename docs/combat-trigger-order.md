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
**Simulator:** `matches`, `breaks` (with the test that shows it) or `not checked`. Names of Python code in these lines
(`start_of_brawl.py`, `OnDeath...`, `Player...`, `action.die_together`) are of the engine used until January 2027. The Rust
engine follows the same rules and the same tests; its orders are in `rust/fight/src/combat/kit.rs` (`start_step`,
`death_step`) and `mod.rs` (`start_of_brawl`, `slays`, `play_deaths`). Write new lines with its names.

## Limits

- The log shows effects (FX, card updates, damage, deaths), not the game's trigger queue. A trigger with no visible
  effect, or an aura recomputing, leaves no line, so rules about those can only be *likely* or *hypothesis*.
- Rare cards appear in few logs. More logs: the tracker's saved logs, players' shared logs
  (`tools/fetch_shared_logs.py`).
- A game update can change combat: re-run the validator then and record the client version here.

## 1. Start of brawl

### TO-007  Robin Wood and the Helm of the Ugly Gosling play in either order, at random
Rule:        In step 0 Robin Wood and the Helm of the Ugly Gosling are one band whose effects play in an order the
             game picks each fight: the same player's same cards, kept from fight to fight, went either way; a
             player's two Robins played one before their Helm and one after; and the two players' Robins and Helms
             interleave (Robin, the opponent's Robin, Helm). The band plays after Ivory Owl, Heartwood, Lordy and King
             Arthur and before the Round Table, Jack's Jumping Beans and the spells. Lightning Dragon's attack comes
             after spells, treasures and Robin Wood (TO-030).
Applies to:  start of brawl
Evidence:    held 73/73 steps; counterexamples: none (validator; shared, local and corpus logs, some fights twice)
Confidence:  likely (the random order); confirmed (the band's place)
Validator:   TO-007 (the band's place; the order within it can't be checked)
Simulator:   matches (`start_of_brawl.py`: band `ROBIN_WOOD_AND_HELM` in `RANDOM_ORDER`; the fight's rng picks which
             plays next, and fight_replay steers it to the card the log shows acting first; the Dragon: TO-030;
             tests/interactions/test_start_of_brawl_order.py)

- The order within the band: the same player's Robin and Helm went Robin first 8 times, Helm first 4 (11 fights).
  Shared 2c3b3ed0 -16 fights 8-13: one golden Robin and one Helm kept all along played R H R R H R, whatever Robin's
  slot or who attacked first; -12 fight 11: Robin, Helm, Robin; game.log of 2026-12-14 round 13 (Pup, Heartwood):
  Helm, Robin. Not decided by the order the cards were bought, the slot, the side that attacks first or the cards' log
  uids. Different players' Robin and Helm: Helm first 8, Robin first 1. Hypothesis: the game sorts its start effects
  by band with an unstable sort, so the order within a band is scrambled rather than uniformly random; the simulator
  picks uniformly.

### TO-020  Other start-of-brawl effects
Rule:        Wand of Weirding casts a spell you buy twice, three times with a Mimic. Forking Rod does the same for one
             that costs 2 or less, discounts included (a dearer spell cast twice shows it was discounted). The extra casts
             of both add up, and a Mimic doubles each.
             A spell you didn't buy is cast once, whatever you have: the one that Genie's Wish casts, and Loki's (he can't
             buy any). Genie's Wish itself is bought, so it is repeated, and each time casts another random spell.
             Every spell cast in a round that acts in the brawl does so, though the fight board shows only the last one
             cast (or none, after one that lets you cast another). The log then names the last one as the source of each
             one's effect ("FX_UNIQUE_POISONAPPLE Hermes'MagicBeans --> RiverwishMermaid").
             The log tells yours apart: a spell you buy has an `ActionCastSpell`, one you don't is only created in the
             Spell zone (`log_parser.ShopSide`, `unbought_spells` in the simulator's input). An opponent's is taken to be
             bought, and to be the only one, until the fight shows otherwise (`with_what_the_fight_showed`).
             Helm of the Ugly Gosling ties: TO-032.
Applies to:  start of brawl
Evidence:    played games (SBBBattleSim#10, #11; Forking Rod: an opponent's Lightning Bolt hit twice); no validator.
             Not bought: Genie's Wish cast twice by a Wand gave a Poison Apple, then Hermes' Magic Beans. The Apple acted,
             once, with only the Beans on the board (2026-12-23 #16); a Toil and Trouble from a Genie's Wish acted once
             with a Forking Rod that had cast two bought Poison Apples the round before (2027-01-01 #12, #11). Hatball Fork
             rules the same for Genie's Wish, and for Loki with a Forking Rod (no log has had that one).
Confidence:  likely
Validator:   none
Simulator:   matches

### TO-030  Start-of-brawl order; the Lightning Dragon's bonus attack comes last
Rule:        Start-of-brawl effects play in the bands of `sbbbattlesim/start_of_brawl.py`. Lightning Dragon's start
             attack is not among them: it is a bonus attack (TO-004) and plays after every start effect: spells,
             treasures, Robin Wood, Lordy, King Arthur, Ivory Owl, Helm (and Ring of Meteors, by the same rule).
Applies to:  start of brawl
Evidence:    11 played fights, 9 different effects before the Dragon, no counterexample (hand count; no validator).
             Pairs also seen in order: Ivory Owl before Smite, Lordy before Lightning Bolt, King Arthur before Helm,
             Robin Wood before Jack's Beans, Helm before Lightning Bolt, Jack's Beans before Lightning Bolt.
Confidence:  likely (Ring of Meteors with a Dragon: hypothesis)
Validator:   none (to do: a start-of-brawl Dragon's ATTACK_EXTRA follows every other step-0 effect)
Simulator:   matches (the `OnStartAttack` phase; test_start_of_brawl_order.py)

Heartwood Elder before Robin Wood and the Helm, and both before the Round Table: every logged fight (TO-007). Every
other order between two bands (Ashwood Elm, Poison Apple; Storm King's snapshot first; the setup
bands) is *hypothesis*: the simulator's original authors' order.
Hatball Fork's rules ("Order of effects") give the same order: Ambrosia; Ivory Owl, King Arthur,
Heartwood Guardian, Lordy, Toil and Trouble and Jack's Jumping Beans; Ashwood Elm; Robin Wood and the Helm; the Round
Table; Poison Apple; the other spells; Ring of Meteors; the Dragon's attack. So Ashwood Elm, Poison Apple and Ring of
Meteors now have a source besides the simulator. Two differences: they put Jack's Beans before Robin Wood (one logged fight has Robin
Wood first, and the log wins), and they say effects within any one step play in random order, where the simulator has a
fixed order for all but Robin Wood and the Helm.
Several Dragons: those of the player who attacks first (TO-033), then the other player's, each side from the lowest slot.
Evidence: 8 of 8 logged fights with a Dragon on both sides (Player.log 2026-12-23 round 12: the opponent, Sad Dracula,
had theirs go first; the simulator had the first seat's) and 45 of 45 pairs on one side. Likely. Hypothesis: with two or
more on both sides, all of the first attacker's go before the other player's (no log). Code: `combat._fight`.

### TO-049  Start-of-brawl spells: the first attacker's, then the other player's; each one's Deck of Many Things last
Rule:        The player who attacks first (TO-033) casts all of their start-of-brawl spells before the other player
             casts any. Each player casts the spells they hold first, then the one their Deck of Many Things makes. The
             Deck glows (`FX_GENERIC_TREASURE_TRIGGER`) before any spell is cast, but its spell card is only created
             when its turn comes. Jack's Jumping Beans, either player's, come before all the spells; the Ring of Meteors,
             either player's, after them all.
Applies to:  start of brawl
Evidence:    27 of 27 fights where both players cast a start spell, from the record files on this machine (December
             2026; two more looked like exceptions, but their second spell was a Monster Book's, killed by the first).
             "The Deck after every held spell, both players'" is not the rule: a Deck whose player attacked first
             cast before the other player's held spell in 3 fights (records 11db8af0, 5cf06c86, d8a82d85), one of them
             with a Deck on both sides. The fight that showed the simulator wrong: Player.log 2026-12-25 round 14:
             the first attacker's Shrivel twice, then the other player's Pigomorph and their Deck's Falling Stars, which
             hurt the Pig. Jack's Beans first 14 of 14, Ring of Meteors last 13 of 13. A Lightning Dragon's bonus attack
             isn't the first attacker's turn: skip it when reading who attacked first.
             Hypothesis: a Poison Apple still comes before every other spell (TO-030): in the logged fights its player
             always attacked first, which fits either way.
Confidence:  likely
Validator:   none (the replay corpus covers the fights)
Simulator:   matches (`combat._fight` prepares the first attacker first; `Player.prepare_combat`,
             `Treasure.register_start_spells`; tests/interactions/test_start_of_brawl_order.py)

### TO-033  Who attacks first
Rule:        Each "you attack first" source is worth 1: hero Sad Dracula, spell Hermes' Magic Beans, treasure
             Hermes' Boots (a treasure counts `times()`, so a Mimic and Celestial Tiger add 1 each). The player with
             more goes first; a tie is a coin flip.
Evidence:    card text; played games. Two copies of the same card count once: *hypothesis* (no log).
Confidence:  likely
Validator:   none
Simulator:   matches (`attacks_first` on heroes, spells and treasures; test_attack_first.py)

### TO-034  A buff spell held in the Spell zone is already on the board and is not cast again at the start
Rule:        A spell that buffs your own characters, Blessing of Athena ("+1/+1 permanently") and Ride of the Valkyries
             ("+4 Attack this brawl"), is already in the stats of the board the fight starts from: the Spell card stays
             in the zone, nothing is cast at the start, no FX plays. This holds for every board, yours or an
             opponent's. Every other start-of-brawl spell (damage, Earthquake, Falling Stars, Pigomorph) does act at
             the start. A spell cast at random at the start (Deck of Many Things) acts whatever it is, Valkyries and
             Blessing included.
Evidence:    Blessing: one played fight (2026-12-09-b #32: the board stayed 11/11), two opponents' fights in the corpus.
             Valkyries: yours cast in the shop, then not again (Player.log 2026-12-16 #6, #26); an opponent's, held and
             never cast, with a Forking Rod that would have doubled it (the same game's #15, round 16: the board was
             +8 Attack short of the simulator's, no FX, no buff lines; shared-beauty #11). Valkyries seen acting is
             always one a Deck of Many Things or The Fates created and cast (2026-12-11-b, shared-medusa-appletree).
             No log shows a held buff spell acting at the start.
Confidence:  likely
Validator:   none (the replay corpus covers the fights)
Simulator:   matches (`Spell.acts_in_the_shop`, set on both spells; SBBBattleSim#28; test_start_of_brawl_order.py).
             An earlier version had this only for the local board (`shop_board`) and cast an opponent's Valkyries at
             the start: that took the Deck's and Fates' random casts for held spells.

## 2. One attack

### TO-036  Whose turn it is: the slot after the last attacker, or a newcomer in its slot
Rule:        Each side keeps the slot of its last attacker. If that character still stands there (it survived, or it
             was transformed: Polywoggle), the side's next attacker is the first character with Attack above 0 in
             the slots after it, wrapping past slot 7. If it doesn't (it died), the search starts at that slot, so a
             character that arrived in it since attacks next: a Last Breath's token, what a Captain Croc swallowed,
             one of Three Big Pigs' Pigs, a Phoenix Feather's return. That holds however many times in a row it
             happens, at least up to the 3 in the logs (see the guard below).
Evidence:    every logged case where a character arrived in a dead attacker's slot before its side's next turn
             (corpus, saved logs, the Sphinx game of 2026-12-10): it attacked next, 105 times, never skipped. Twice the
             last attacker had been transformed (Polywoggle: 2026-12-09-b fights 3 and 25) and the turn moved on.
             The longest run of different characters from one slot in the logs is 3 (2026-12-10 fight 12: Captain
             Croc, then Three Big Pigs, then a Big Pig, from slot 6). That fight is what disproved the simulator's
             old cap: it gave the turn away after five calls in a row that didn't advance the slot, counting dead
             attackers' empty slots, so it skipped the Three Big Pigs and the Queen of Hearts in slot 7 attacked.
             The game's own guard against a slot that refills forever: "if the same slot attacks 5 times in a row,
             the order moves to the next slot anyway" (Hatball Fork's rules, Combat; hypothesis, no log). It fits the
             logs, where the longest run is 3. The simulator has no such guard and relies on its fight's turn limit.
Confidence:  confirmed
Validator:   none (the replay corpus covers it)
Simulator:   matches (`Player.get_attack_slot`; SBBBattleSim test_attack_order.py)

### TO-039  Before the blows: the attacker's side's triggers, then the defender's, then Medusa's transform
Rule:        Once the target is chosen, and before any damage, three things play in this order:
             1. the attacker's side's "when it attacks" triggers: Oni Tyrant's +13/+13 on an attacking Monster, Spear
                of Achilles' +7/+7, The White Stag's buff behind it, Cupid marking its target;
             2. the defender's "when I'm attacked": Rotten Appletree lowers the attacker's Health to 1 (melee or ranged
                attacker alike);
             3. Medusa's "first transform it into a Statue", last, just before the blows.
             Both Medusa and the Appletree say "first", so the card text doesn't decide between them; the log does. An
             Appletree that Medusa attacks still leaves her at 1 Health, and an Oni Tyrant's bonus on an attacker
             that hits an Appletree is lost to the Appletree (the attacker ends at 1, not 14).
Evidence:    held 56/56 steps; counterexamples: none (validator, every local log and the shared ones). By pair (the
             logs overlap a little): Oni Tyrant's buff before the Appletree's, 5 of 5 (melee and ranged
             attackers, e.g. a Wretched Mummy 198/197 lowered to 198/1); the Appletree's before Medusa's transform,
             5 of 5 (two shared games: Medusa 10/10 -> 10/1, then the Statue); Oni Tyrant's buff before Medusa's
             transform, 42 of 42. Ranged attackers on an Appletree are lowered too (36 attacks). Hatball Fork's
             rulings agree on both pairs. Spear of Achilles and The White Stag with an Appletree: no log; they are in
             step 1 because their text is the same kind as Oni Tyrant's (hypothesis).
Confidence:  confirmed
Validator:   TO-039
Simulator:   matches (`combat.attack`: OnPreAttack, OnPreDefend, then OnPreStrike, Medusa's event; SBBBattleSim
             test_before_the_blows.py). Before, Medusa transformed at OnPreAttack, so the Appletree's OnPreDefend
             found a Statue and Medusa kept her Health (shared logs: 5 of 5 diverged).

### TO-005  The attacker's damage line comes first, then the defender's; a ranged attack takes none back
Rule:        `DealDamage` of the attacker's hit precedes the defender's; a ranged attacker has no return hit.
Evidence:    held 1044/1044 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-005
Simulator:   matches

### TO-004  A bonus attack (Court Wizard, Lightning Dragon) is the last effect of the step
Rule:        `FX_GENERIC_ATTACK_EXTRA` plays after everything the attack set off; the bonus attack is the next step.
Applies to:  every bonus attack. What the bonus attack itself sets off before its blows (TO-039: Rotten Appletree
             lowering the bonus attacker, Oni Tyrant's buff on it) plays after it, before its Attack line.
Evidence:    held 101/101 steps; counterexamples: none (validator, 5 log(s))
Confidence:  confirmed
Validator:   TO-004
Simulator:   matches (SBBBattleSim#9)

"Attacked and killed" is every character the attack damages, not only its target: Doombreath's splash killed a
Wizard and a Royal behind the target and each brought a bonus attack (Player.log 2026-12-16, round 16). A Royal that
Phoenix Feather returns still counts: the return puts the same object back on the board, which must not cancel
the Wizard's pending trigger (the death events are not "gone since" while the character is on the board again).

Each attack has its own queue of bonus attacks. They play when that attack has played out, each followed by what it
set off in turn, *before* the bonus attacks that an attack higher up is still waiting to make: with two Wizards
queued by one death, the first Wizard's attack kills an enemy Royal, the enemy Wizard answers, and the second of my
Wizards (and the repeats the reply queued) play in that order: reply and its subtree first, the older sibling last
(`combat.attack`; test_courtwizard.py). The queue had been one per player, which put the older sibling ahead of the
reply's own attacks.

A Court Wizard's bonus attack is made from the slot the Wizard holds when it plays (it may have been brought back
into another slot meanwhile).

A bonus attack goes at the bonus attacker's enemy, whoever made the attack that set it off. When Cupid turns a
character on its own side and that kills a Royal, the Wizard still attacks the other player: game.log 2026-12-14,
round 14 (a Great Pumpkin, redirected by the opponent's Cupid, killed our Princess Peep; the Wizard then hit the
opponent's Captain Croc). Every bonus attack in the logs (39 in the corpus, about 85 in other logs) targets the other
player. The simulator had sent it back at whoever attacked, which was the Wizard's own side here; it now uses the
Wizard's opponent (SBBBattleSim `combat.attack`). "One of your Royals" reads the tribes the character has then: with
The World Tree ("Your characters count as all types") any character is a Royal, and the same fight's Wizard made a
bonus attack for a Statue, a Wizard's Familiar and a Nian that were attacked and killed.

### TO-006  Slay plays after the death of the slain character
Rule:        A `SLAY` / `SLAY_ROYAL` effect comes after a `Death` in the same step.
Evidence:    held 205/205 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-006
Simulator:   matches

### TO-041  A character's slay abilities play one after the other, each with its extra triggers
Rule:        When a character kills, its slay abilities (its own, the ones a Support gives it, Trophy Hunter's
             Last Breaths) play in the order of their priority, and each plays all of its triggers, with what it sets
             off (Baba Yaga's extra triggers, the slay watchers: Shadow Assassin), before the next one starts. They
             play before the Last Breaths. A dead attacker without a Last Breath has left by then (its slay's summon
             can take its slot: Southern Siren), one with a Last Breath still holds its slot (TO-006, TO-010).
Evidence:    Player.log 2026-12-16 fights 14 and 15 (corpus 2026-12-16-merlin): Trophy Hunter's Empress Pea died
             killing, with two Riverwish Mermaid slays and her Last Breath as a slay, each re-triggered five times
             by Baba Yaga. The ten Mermaid gains (+1/+1 each) all came before the first of her six Last Breath
             effects, which gave her supports 83 Attack each, her Attack after the gains (the simulator ran five
             Last Breaths at 73, then the gains, then the last at 83: 454 against 504). Only that one fight tells the
             order of abilities with extra triggers. Slot holding: a Southern Siren (no Last Breath) that died slaying
             summoned its copy into its own slot on a full board (2026-12-14 fight 10), while a Princess Peep (a Last
             Breath) put her slay Sheep around her slot (TO-010).
             The slay watchers of the side ("when one of your characters triggers a Slay": Jormungand, Shadow
             Assassin, Bad Moon) see it as it plays, those the ability itself brought in included, though a dead
             slayer has left the board: a golden Southern Siren died slaying a golden Jormungand, and both copies got
             +40/+40 for her slay (2026-12-11 fight 17).
Confidence:  likely
Validator:   none (the replay corpus covers the fights)
Simulator:   matches (`combat._slay`: one executor per ability, so an ability's reactions come right after it;
             test_advanced_slay.py; `action.die_together`: the dead attacker with a Last Breath keeps its slot, via
             `Player.leave_board(hold_slot=True)`, until the slays are done, its auras and supports end as for
             the others; no per-card flags). An earlier version ran every ability once, then all the extra triggers
             last-ability-first, and held a Support's slay back until the dead had left.

## 3. Death resolution

Characters that die at the same moment (both fighters of an attack, the targets of one effect) resolve like this:

1. They all leave the board, and their auras and supports end (TO-002). A dead attacker that has a Last Breath
   still holds its slot until step 2 is done (the others free theirs: TO-041).
2. An attack's slay plays (TO-006). Exception, TO-010: a character that died slaying (Trophy Hunter) has its
   Last Breath here, while the dead still hold their slots.
3. The cards watching for deaths play, each with everything it sets off, nested deaths and their Last Breaths
   included: Ancient Sarcophagus, Queen of Hearts, Water Wraith, Ring of Thunder (TO-008, TO-009, TO-012).
4. The dead characters' Last Breaths (TO-001), each followed by what it summons (TO-003).

An attacker with an "after I attack" ability (Copycat) splits steps 3 and 4 in two: its own death's part, the ability,
then the rest (TO-044).

Also, from SBBBattleSim#12 (143 death steps in the saved logs; no validator for these): Phoenix Feather, Charon and
Coin of Charon come first; Mordred comes after the Last Breaths, and Time Flies after those that summon but before the rest (TO-022); at equal priority watchers come before
Last Breaths; a dead character keeps the stats it died with. Last Breath order between characters: TO-040 (the
summoning ones first, then the attacking side's, then from the highest slot).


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
Simulator:   matches for Last Breaths of the same kind (TO-040 b). The validator's counterexamples are mostly
             TO-040 a: a summoning Last Breath on the attacked side goes first.

### TO-040  Last Breaths of characters that die together: summoning ones first, then the attacker's side, then the highest slot
Rule:        Among the Last Breaths of one death step (after the priorities above: Phoenix Feather, Wombats in
             Disguise, ...):
             a. those that summon play before those that don't, on both sides; Three Big Pigs' plays after the other
                summoning ones, on both sides;
             b. then, in an attack, the attacking side's before the attacked side's;
             c. then, on one side, from the highest slot (the order the log lists the deaths), attacked or not.
Evidence:    83 death steps with two or more Last Breaths in this machine's logs and the shared logs (2026-12-16;
             scratchpad script lb_rules.py). The old simulator order (first player, then highest slot) fit 40 of
             them; this rule fits 76, and every one of the 8 same-side steps.
             a: about 20 steps where a summoning Last Breath on the attacked side came before the attacker's
             non-summoning one (Papa Bear, Princess Peep, Black Cat, Tweedle Dee, Wombats before Friendly Spirit,
             Monster Book, Puff Puff, Lucky, Good Boy, Wretched Mummy). game.log 2026-12-14 fight 10 (round 11,
             line ~52148): a Three Big Pigs attacked by our Mummy put Pigs into the two free slots, then the Mummy
             killed a Riverwish Mermaid; the simulator had the Mummy first and a third Pig in the Mermaid's slot.
             Pigs last: game.log 2026-12-14 fight 14 (round 15, line 70198): Doombreath killed a Papa Bear (slot 1,
             attacked) and the Three Big Pigs behind it (slot 5): Mama Bear first, then one Pig. Shared logs: a
             Captain Croc (attacked) before the Three Big Pigs behind it, twice (cc1c4146 s7029d94-1 fight 16,
             ff48249d s2c95da1-2 fight 15), and a Baby Bear (attacked side) before an attacking Three Big Pigs
             (ff48249d s2c95da1-2 fight 12).
             b: identical Last Breaths on both sides (Black Cat, Friendly Spirit, Puff Puff, Prized Pig, Lucky,
             Wretched Mummy): the attacker's first in 9 of 10 steps.
             c: Friendly Spirit 5 before 4 (both hit by Doombreath), Princess Peep 5 before Black Cat 4 and Black
             Cat 1 before 0 (start-of-brawl damage), Wombats in Disguise 5 before the attacked one at 1 (corpus
             2026-12-11 fight 14: this is why it is not "the attacked character first", which fits the Papa Bear
             and Croc steps too).
             Exceptions (open): Black Cat (attacked) before Black Cat (attacker), once (s7f17701 fight 6); Captain
             Croc (attacked) before an attacking Papa Bear and an attacking Black Cat; Tweedle Dee (attacked) before
             an attacking Great Pumpkin; an attacking Monster Book before Tweedle Dee (attacked). Croc may rank
             early as Pigs rank late; no log settles it. A Wretched Mummy that died slaying under Trophy Hunter plays
             its Last Breath first (TO-010), not an exception.
Confidence:  likely (a, b); hypothesis for why Three Big Pigs plays late (the game's own per-card order, perhaps;
             its Pigs are the one summon with the `SUMMON_JUMPING` effect)
Validator:   none (scratchpad lb_rules.py scored the candidates)
Simulator:   matches (engine: `action.die_together` orders Last Breaths by priority, then summoning first with
             `OnDeath.summon_rank`, Three Big Pigs 1, then `attacker`'s side, then slot; SBBBattleSim simfix-lborder)

### TO-003  What a Last Breath summons appears after the Last Breath's effect line
Rule:        `LASTBREATH` of Black Cat, then `Cat` is created. (Only Black Cat is checked: other summoners' lines
             name the token and vary.)
Evidence:    held 56/56 steps; counterexamples: none (validator, 6 log(s))
Confidence:  confirmed
Validator:   TO-003
Simulator:   matches

### TO-022  Time Flies comes out after Last Breaths that summon, before every other Last Breath, on both sides
Rule:        When a death brings Time Flies out of the hand (how many: TO-042), each takes the first free slot after the Last Breath
             summons of that death step, Muerte's double included (TO-048) (a Black Cat's Cat takes the dead character's slot first), and before
             every Last Breath that doesn't summon, on either side. So those Last Breaths can reach it: a Last
             Breath that gives to a group of "your characters" (Good Boy: "your other Good characters") includes
             it if it is Good, and the other side's Wretched Mummy ("a random enemy") can hit it. Time Flies is
             Animal only: in the Good Boy fight a Crown of Atlas made it Good as it arrived.
Evidence:    round 12, 2026-12-09, Player-prev.log: Vulture buff, Time Flies, then Good Boy's Last Breath
             reaching it. game.log 2026-12-14 fight 8 (round 9): an opponent's Brave Princess and our Wretched
             Mummy traded, her death brought out a Time Flies, and the Mummy's Last Breath then hit that Time
             Flies for 17 (lines ~41857-41874); the simulator had the Mummy fire first and hit Monster Book.
             Consistent sightings (the Last Breath after the Time Flies, no visible effect on it): Monster Book
             (same side), Friendly Spirit (same side), Puff Puff (other side), Wretched Mummy (same side). Summoners
             before it: Black Cat, Baby Bear, Wombats in Disguise (same side). No validator (it would also need
             Last Breaths found by the dead card, not by a `LASTBREATH` FX: the Mummy's is
             `FX_UNIQUE_WRETCHEDMUMMY`).
Confidence:  likely
Validator:   none
Simulator:   matches (engine: `action._death_priority` moves every Last Breath of the death step that isn't
             `OnDeath.summons` to just after a pending hand summon that `arrives_before_other_last_breaths`)

### TO-042  Every Time Flies in the hand answers the same death, while there is room
Rule:        A death brings out all the Time Flies in its owner's hand, golden or not, one after the other in the order
             of the hand (section 5, "Which hand card comes out first"), each into the first free slot of the spawn
             order from the dead character's slot (TO-021). Room is any free slot on the board, not only the one the
             death freed, counted after the Last Breath summons (TO-022). A Time Flies with no room stays in the hand
             and answers the next death (a Time Flies' own death too).
Evidence:    Player.log 2026-12-21 fight 28 (round 15), line 134191: a Baby Bear in slot 2 died with slots 3 and 4
             empty; Papa Bear took slot 2, and two golden Time Flies came out into slots 3 and 4. The third, a regular
             one, waited through two deaths whose Bears filled the freed slot, and came out when a Mama Bear left one.
             It replaces "one per death", which rested on fights where a death left room for one only: in all the
             other logged deaths that brought one out with more waiting (10 fights of the logs at hand, either side),
             the board was full again right after it. No logged death brought one out and left both a free slot and a
             Time Flies waiting. Several characters dying together with two or more in the hand: no log; the simulator
             lets the first death of the step (the highest slot, attacking side first) bring them all out, once every
             dead character has left (*hypothesis*).
Confidence:  likely (one fight with room for two; the others fit both rules)
Validator:   none (the replay corpus)
Simulator:   matches (`TimeFliesFromHand`: each card in the hand has its own trigger, `Player._hand_aura`)

### TO-044  "After I attack" plays after what the attacker's own death sets off, before what its target's death does
Rule:        Copycat's ability ("After I attack, trigger the Last Breath abilities of the characters behind me") plays
             once its own death, if it died, has played out: the effects watching for it (Ring of Thunder, Bearded
             Vulture) and what comes out of the hand (Time Flies, Mordred's character). Whatever its target's death
             sets off (Last Breath, Water Wraith, Ring of Thunder) comes after the ability.
Evidence:    all the Copycat attacks in this machine's, the corpus and the shared logs (2026-12-22).
             Its own death first: Player.log 2026-12-22 fight 11 (round 12), line 72169 (corpus 2026-12-22): on a full
             board a Copycat in slot 1 died, Ring of Thunder and the Vulture answered, Time Flies took slot 1, and the
             Three Big Pigs' Last Breath it then triggered found no room (the simulator had a Pig there); same fight,
             line 72209, and shared log s986d9bf6 line 12769 (Ring of Thunder before the Pigs); same day's
             Player-prev.log line 37103 (Mordred's character before a Friendly Spirit and a Wretched Mummy).
             Before the target's: 5 steps where the target's Last Breath came after the ones Copycat triggered (The Great
             Pumpkin, Three Big Pigs, Princess Peep, Friendly Spirit, Monster Book), one
             with a Water Wraith's buff and one with a Ring of Thunder's also after them. Counterexamples: none.
             Open: when the target leaves the board. Its Death line comes before the ability in 6 steps where Copycat
             lived, but after it in 2 others, and in all 3 where both died and Copycat's ability showed in the log.
             A target dead but not yet logged so was not hit by the spells the ability cast. The simulator takes both
             off the board first (TO-002). What happens when both die and both deaths set something off: no log;
             the simulator plays the attacker's, the ability, the target's (*hypothesis*).
Confidence:  likely
Validator:   none (the replay corpus)
Simulator:   matches (`combat.attack` hands `OnPostAttack` to `action.die_together` as `after_death_of`;
             test_after_attack_order.py). It used to play with the slays, before every death effect.

### TO-045  Romeo's Juliet comes back with her own stats (the game changed in December 2026)
Rule:        Romeo's Last Breath summons the dead Juliet with the stats she had by herself. What her board lent her
             (auras, Supports) stays behind, and is lent to her again where she stands now, once.
             Until 2026-12-16 she kept what she was lent when she died, and got it again on top.
Evidence:    43 of her returns in this machine's record files (data-sources.md section 2) and 13 in logs. The same
             treasure goes both ways, so it is the date and not the card:
             - kept: 2026-12-06, Sword of Fire and Ice: a 7/7 came back 7/13. Also Mihri (2026-12-07), Jack's Giant
               (2026-12-08), Sporko's Support (2026-12-10), The Fates and Three of Swords (2026-12-16 12:42).
             - left behind: 2026-12-22, The Singing Sword: a 29/14 (+15 of it lent) came back 16/16. 2026-12-23, Sword
               of Fire and Ice and Fountain of Youth: a 9/15 came back 7/7, then +14/+14, then +8/+2.
             The client's BuildId and card database are the same on both sides: the server changed.
Confidence:  likely (two returns with something lent since the change)
Validator:   none
Simulator:   matches the game as it is now (`Character.own_copy`, which Southern Siren's copies use too; test_romeo.py).
             Five older corpus fights replay under the old rule (`old_rules.JULIET_KEEPS_LENT`): 2026-12-07 #24,
             2026-12-11 #9, 2026-12-16 #25 and #27, shared-golden-pea #7. Tweedle Dee's Dum still had the Dee's lent
             stats on 2026-12-21; no log since shows one that was lent any.

### TO-048  Muerte's double plays straight after the Last Breath it doubles, before a Time Flies comes out
Rule:        "Double your first Last Breath ability each brawl": the double plays right after the Last Breath it
             doubles, before what the death sets off next, so a doubled summon takes the next free slot before a Time
             Flies does. When several of your Last Breaths trigger together, the last one to play is the one doubled.
             The log has one `LASTBREATH` line for both.
Applies to:  deaths; Copycat's triggers alike (hypothesis, the original authors' test)
Evidence:    Player.log 2026-12-23: round 16, line 159353, a Baby Bear in slot 3 died with slot 4 empty and two Time
             Flies in the hand: two Papa Bears, no Time Flies; round 17, line 170604, a golden Wombats in Disguise summoned
             Fanny and Empress Pea before any Time Flies. In every other logged double of a single Last Breath
             (Friendly Spirit, Monster Book, Black Cat) nothing comes between the two. Several together, two fights
             (corpus shared-burn-beard): fight 13, Friendly Spirits in slots 5 and 6: slot 6's once, then slot 5's
             twice; fight 16, a Captain Croc, then Three Big Pigs that filled the board: the Croc wasn't doubled,
             though two slots were free after it.
Confidence:  likely (before a Time Flies); hypothesis for which of several is doubled (the lowest slot's, after all the
             others, fits both fights too)
Validator:   none
Simulator:   matches (`action._play_deaths`; before, the double waited for the whole death step; test_muerte.py)

### TO-046  The stats a summoner gives its summon are a bonus: Echowood gains them too
Rule:        "Summon a character and give it my Attack and Health" (Wombats in Disguise, Tweedle Dee): the new character
             gains what it is given, on top of its own stats. Echowood gains the gift, not the card's own stats, and
             the summon's own ability on bonuses sees it (Burn Beard). The log's `CreateCard` already includes the gift.
Applies to:  summons that are given stats by the character that summons them
Evidence:    Player.log 2026-12-23 round 13, line 62352: a 16/16 Wombats summoned a Baba Yaga (3/6) at 19/22, and
             Echowood went 97/26 -> 113/42. Another saved game, round 16: a golden Wombats 34/39 summoned a golden
             Amy, 12/12 -> 103/118 with Geppetto and Summoning Portal, and Echowood gained the same +91/+106. Burn
             Beard (4/20) came out 14/46 from a 10/16 gift. Tweedle Dee: Hatball Fork's ruling.
Confidence:  likely
Validator:   none
Simulator:   matches (`Player.summon(gift=...)`; test_summon_gift.py)

### TO-047  A Last Breath uses the stats its character died with, even when Phoenix Feather has brought it back
Rule:        Phoenix Feather's return arrives before the Last Breath of the same death. What the return gains on arriving
             (Summoning Portal, Bearstine) doesn't count for that Last Breath: "my Attack and Health" is what the
             character had when it died.
Applies to:  Last Breaths that give or deal the character's stats: Wombats in Disguise, Tweedle Dee, Good Boy, Friendly
             Spirit, Empress Pea, Wretched Mummy
Evidence:    Player.log 2026-12-23 round 17, line 170604: a golden Wombats died 30/30, came back 96/96, and its Last Breath
             summoned a golden Fanny at 68/68 (8/8 + 2 x 30), not 200/200. The others: hypothesis, the same rule.
Confidence:  likely
Validator:   none
Simulator:   matches (`Character.last_breath_stats`; test_phoenix_feather_return.py)

### Still to settle
- Whether Friendly Spirit's pick can be the Time Flies that came out with it (one sighting: it picked another
  character), whether a summoning Last Breath on the *other* side also comes before the Time Flies (no log; the
  simulator keeps it first), and whether Mordred's summon also comes before the other Last Breaths (hypothesis:
  the simulator leaves Mordred after them). The one logged Mordred summon (Player.log 2026-12-21, round 13) came
  after the other side's Baby Bear's Last Breath, which summons; no log has him beside one that doesn't.
- Summoning Last Breaths before the others in every death step, Time Flies or not: now adopted (TO-040 a), with
  ~20 logged steps for it; it also explains the Princess Peep before Friendly Spirit exception below.
- Mordred with an empty hand or a full board (the simulator spends the trigger, and the card stays in hand): no log.
- **Order between Last Breaths of different sides.** Settled for most steps by TO-040 (summoning first, then the
  attacker's side); its exceptions are listed there. Deaths outside an attack (spells, effects) still use the first
  player's side first: no log has shown Last Breaths on both sides there.
- Whether a summon fills a slot freed by a simultaneous death before another Last Breath plays.

## 4. Summons and transforms

### TO-031  A Trojan Donkey summons at once if there is room, else after the deaths of what hurt it
Rule:        When a Donkey survives damage and its side has a free slot, it summons at once, even in the middle of an
             effect that hurts several characters (Falling Stars, Ring of Meteors): the summon arrives before the
             effect's remaining hits and deaths, and the effect, whose targets were fixed when it began, doesn't hurt
             it. With no free slot, the summon waits until the deaths that effect caused and their Last Breaths have
             played, then takes a slot still free, if any (a Last Breath's summon gets the freed slot first).
             After an attack's single hit nothing on the Donkey's side has died, so on a full board it summons nothing.
Evidence:    7 Falling Stars / meteor hits on Donkeys, all fitting, none against: with room, the summon came straight
             after the Donkey's DealDamage, before the next one (a game of 2026-12-14, fight 4: a Baby Dragon
             took the last slot and Princess Peep's Last Breath found room for one Sheep; shared logs 2c3b3ed0 -11,
             e1abebad meteors); with a full board, Death and Last Breath lines (Black Cat's Cat) came first, then the
             Donkey summons into the freed slots (shared e1abebad, two Donkeys, and the old "stars -> units die ->
             donkey ability" report, a full board); full boards with no deaths on the Donkey's side: no summon.
Confidence:  likely for the Donkey. Hypothesis: that "wait for the deaths when there is no room" is a general rule
             for summons set off mid-effect. The Donkey is the only character that summons on surviving damage, so
             nothing else tests it; other on-damage triggers (Darkwood Creeper, Angry) play at once in the same logs.
Validator:   none
Simulator:   matches (TrojanDonkeySummon: `Player.has_room`, else `Action.after_resolve`;
             test_fallingstars_damageorder.py)

### TO-021  Where a summon appears
Rule:        The slot is the first empty one in this order, by the starting slot:
             1: 1 2 3 4 5 6 7; 2: 2 3 4 1 5 6 7; 3: 3 4 2 1 5 6 7; 4: 4 3 2 1 5 6 7;
             5: 5 6 7 2 1 3 4; 6: 6 7 5 3 2 1 4; 7: 7 6 5 4 3 1 2.
Evidence:    the simulator's table (`utils.get_spawn_positions`) replays 101 logged fights with no "summons"
             divergence; no validator
Confidence:  likely
Validator:   none (to do: compare each `CreateCard` slot with the dead character's slot and the free slots)
Simulator:   matches (same table)

A Reduplicator ("the first character you summon each combat is copied") copies the first character of the batch
summoned and places the copy by this table from that character's slot, not the last one (corpus 2026-12-16 fight 25: Princess Peep's four Sheep, the copy
of the Sheep that came first; the simulator had copied the last).

Established by fight replay (SBBBattleSim#12): Three of Swords gives +3 Attack to every character, summons and
transforms included; Shoulder Faeries copy the strongest Evil's Attack and keep the Wombats' buff; The Great Pumpkin
summons for itself first, then for those that died in its own slot before it (a Croc that gave the Pumpkin), then for
the other dead, each in the order they died (when there is no room for all, the highest levels; Hatball Fork's ruling
says so too); a character summoned into the back row gets no Banner of Command support.

- **The Great Pumpkin's own slot.** 52 Last Breaths in this machine's record files could be read well enough to test.
  "Its own slot's dead first, then the rest in the order they died" explains 51. 7 of them don't fit plain death order
  (nor does croc-bait-eleven round 12), and 4 others don't fit going slot by slot. The one left over has a Phoenix
  Feather returning a Pumpkin, where the record doesn't tell which one died. Likely. Code: `PumpkinKingOnDeath`.
- **Transforms.** A transform (Polywoggle, Medusa, Pigomorph) turns that character, and only if it is still there:
  a Polywoggle that died in its trade doesn't transform what was summoned into its slot. Evidence: a played fight;
  likely. Code: `Player.transform(old, new)`, `Player.can_transform`. Medusa's comes last before the blows, after the
  defender's own reaction (TO-039). Her Statue is a character of the defender's side, so that side's auras reach it
  (a Sword of Fire and Ice's +6 Health in the front row: 0/3 -> 0/9 in a shared game; the simulator matches).
  What a character is turned into has none of its abilities (a Good Boy turned to stone has no Last Breath), but it is
  still the same starting character, so Mirror Mirror summons a 1/1 copy of what it was turned into. Evidence: corpus
  2026-12-23, rounds 17 to 19: all 4 starting front-row characters Medusa turned to stone left a 1/1 Statue when they
  died (0/6 plus its side's auras, then 1/1 plus the same auras), and those copies left nothing when they died; a
  Hercules turned to stone in the back row left nothing. No other log has a transform on a Mirror Mirror board (119
  looked at). Confirmed for Medusa; hypothesis for a golden Medusa, Polywoggle and Pigomorph (same code). Code:
  `Event.kept_through_transform`.
- **Phoenix Feather return.** The same character comes back with the stats it died with, at full health, not as a
  fresh card: its own "when I'm summoned" effects don't run again (Shoulder Faeries keeps its Attack). Evidence:
  Player.log 2026-12-09 fights 29 and 31 (a Shoulder Faeries died 77/92 and came back 77/92; one that started
  114/87 and died 92/85 came back 92/86), and a third Faeries return in a later fight; likely. Other cards'
  "when you summon" reactions to a return still fire: hypothesis, no log. Code: `Player.summon(returned=True)`.
- **Phoenix Feather claim.** The Feather is used up by the first death of the character with the highest Attack at
  the moment it dies (the dying character counted with the living ones), whether or not that character can come
  back: a Humpty Dumpty that is the highest when it dies uses it up, nothing is summoned, and a later highest-Attack
  death isn't returned. Evidence: 26 Feather boards in the logs (Player.log and saved logs, the corpus, shared
  games; duplicates counted once), 22 of them with a highest-Attack death. In every one the first highest-Attack
  death came back and no later death did, and deaths of lower-Attack characters before it didn't use it up. With
  Mimic and a full board only one copy arrives (one free slot). No log has a Feather owner's highest-Attack death
  that can't come back: the Humpty case is Hatball Fork's ruling, likely. Code: `PhoenixFeatherOnDeath` claims
  before it looks in the graveyard (Humpty leaves it at priority 1001, before the Feather at 1000).
- **Random summons.** A random summon (Trojan Donkey, Pumpkin King, Wombats in Disguise) with no room picks nothing
  (`Player.summon_random`). Hypothesis: Pumpkin King fires OnSummon once per summon, not once per batch.
- **Quest characters in random summons.** Wombats in Disguise never summons a Quest character (or another Wombats).
  The Great Pumpkin can: it summoned Princess Wight 7 times in 237 logged summons. So the exclusion belongs to the
  card, not to every random summon. Trojan Donkey summoned no Quest character in 63 logged summons, where about 4.4
  were expected if Quest characters were in its pool (P ≈ 1%). Wombats summoned none in 36, about 2.3 expected
  (P ≈ 10%). Polywoggle transformed 7 times, too few to tell. Confidence: Wombats likely (Hatball Fork plus the
  logs); Trojan Donkey *hypothesis* from the logs alone (no ruling says so). The simulator excludes Quest characters
  in Wombats' and Trojan Donkey's own pools, not in the shared `character_registry.pool` (The Great Pumpkin,
  Polywoggle).

### TO-035  What a Captain Croc summons
Rule:        A Croc's Last Breath summons the character Croc Bait swallowed, into the Croc's slot, with the stats it
             had by itself when it was swallowed (shop buffs to the Croc stay the Croc's). What the board lent it then
             stays behind: auras, Supports, its own aura (Scion of the Storm's "+2/+2 for each spell you have cast").
             It comes out as any summon does (the `CreateCard`), and the side's auras are lent to it again, its own
             aura included, as they are at that moment. So a treasure you got after the swallow is not taken off it.
             What it was given "this brawl" (Blaze of Glory) is still on it in the brawl of the same round.
             A copy a card makes of a Croc in a fight (Southern Siren) holds the same card: each copy summons it too,
             with its *lasting* stats only (no "this brawl" bonus), as they are when the copy dies: what the card has
             gained permanently in the fight since is there. A golden Croc (three combined, or one upgraded) holds what
             the three held, in the order FX_TRIPLECARDS_START names them, and summons it all in that order: the
             first into its slot, the rest in the spawn order from there (TO-021). Croc Bait cast twice (Wand of
             Weirding, Forking Rod) swallows the character, then the Croc it made: a Croc holding a Croc, which comes
             out as a Croc and gives back the character when it dies in turn. One cast can swallow several of your
             characters, board and hand, each turned into a Croc holding it (in the log: each card removed, then its
             Croc made in its place). A plain copy of a Croc (Evil Twin) holds nothing, and its Last Breath summons
             nothing.
Evidence:    one played fight (2026-12-09 b, round 17: a golden Wicked Witch of the East swallowed at 208/52 came
             out 208/52 in the Croc's slot; the Croc had been buffed to 11/11 since). Summons in 385 logged fights:
             the `CreateCard` stats are the card's own, and 272 of them change in the next update (auras, buffs).
             That auras, Scion's included, are worked out again: player knowledge (Jake, 2026-12-10).
             Golden Crocs, from the game's record files (data-sources.md section 2), 2026-12-06:
             - 23:22 round 16, yours: a triple of Crocs holding a Scion, a golden Monster Book and a golden Great
               Pumpkin (named in that order) came out Scion, Monster Book, Pumpkin in slots 7, 4, 3 (5 and 6
               taken). The other golden Croc, a triple of two Crocs made with Wand of Weirding (each shows as the
               swallowed card removed, a Croc made, that Croc removed, another made) and an Evil Twin copy, gave
               two Crocs in 6 and 5 with the rest of the board empty: the copy brought nothing. Those Crocs gave
               the Scion and the Pumpkin. The second Evil Twin copy (Wand: two) died with nothing coming out.
             - 22:25, an opponent's golden Croc in slot 7 gave a Croc, a Scion and a Scion in 7, 5, 4 (6 taken);
               that Croc gave a golden Great Pumpkin.
             Every slot matches TO-021.
             2026-12-16 round 16 (yours): one Croc Bait cast on a Scion swallowed all eleven characters on the board
             and in the hand (Black Prism: "When you buy and cast a spell directly on one of your characters, cast it
             on all of them"), the Scion last. The final fight's Crocs gave back exactly what each one's removal-then-Croc pair
             said, a golden Croc short of room leaving its last card inside.
             A copied Croc, and own stats: 2026-12-23-b round 16 (yours; three Crocs combined for a Fairy Queen's Wand,
             +7/+7, after the swallow). An opponent's golden Southern Siren slew one of the Crocs, and both of its
             copies summoned the same Darkwood Creeper.
             - Creeper: 3/10, then Fierceify +10 Attack (permanent), Blaze of Glory +10 (this brawl) and Jekyll's
               Concoction +3/+3 (permanent). Your own Croc summoned it 26/13. It survived a hit (+1 Attack
               permanently), and both copies then summoned it 17/13: 26 - 10 + 1. The -10 fits exactly. That the +1
               is the first Creeper's is *likely*: this fight only, no other log has a copied Croc.
             - Aon came out 62/15 and became 69/22: the Wand is lent, never taken off.
             - Cupid and Wombats in Disguise, swallowed while a golden Boom Hilda's Support gave them +20 Attack
               (shown at 47 and 85), came out at 27 and 65.
             Hatball Fork's ruling for the real game says the same of what lasts ("summoned with all of its permanent
             bonuses. It doesn't keep bonuses that would normally wear off"), but not that yours keeps Blaze.
Confidence:  likely; hypothesis for a Croc copied by Reduplicator or by Phoenix Feather with a Mimic (taken to be as
             Southern Siren's copies).
Validator:   none
Simulator:   matches (`SwallowedCard`, `CaptainCrocLastBreath`, `Character.carried_by_a_copy`;
             tests/interactions/test_captain_croc.py). A swallowed card is given with its own stats, and the part of
             them that is for this brawl (`this_brawl`). Every copy of a Croc shares the card's lasting stats, and a
             buff whose card says "permanently" (`permanent=True`) adds to them. `simulate.own_stats` takes off a
             card what a board lends it.
             The tracker follows your own Crocs from the cast, on the board and in the hand (`log_parser.Crocs`:
             during a Croc Bait cast, the card removed is held by the Croc made on the next line), and works out a
             card's own stats at the swallow, from the board the spell was cast on (`log_parser.ShopSide`). Until
             2026-12-23 the simulator did that at the start of the fight, with that board's auras: wrong as soon as
             the board had changed. What came out of a Croc has its own stats already.
             Your spell count is the log's: one for each `ActionCastSpell` and for each spell created in the Spell zone
             (what Genie's Wish and Loki cast: a Scion of the Storm grew by two spells for a Genie's Wish and its Gigantify,
             2026-12-23-b), but one for each of your characters, board
             and hand, for a spell Black Prism casts on all of them (each is a spell cast: Scions of the Storm grew by
             11 spells with 11 characters and by 9 with 9, on every such cast logged, 2026-12-16 and 2026-12-23). The
             repeats of Wand of Weirding and Forking Rod don't count (2026-12-10: four Scions out of Crocs counted 56,
             59, 75 and 94, each exactly the lines). Without a count (an opponent) the simulator reads the board's
             Scions as an upper bound: their stats include what they gained themselves, so a golden Scion with +5
             Health of its own read one spell too many (2026-12-10 round 14).
             What a Croc's character gains permanently in a fight is the card's from then on: a golden Vain-Pire came
             out 17/17, slew once (+2/+2), and next came out of its Croc 19/19 (2026-12-16 rounds 13 and 15). The
             tracker takes it from the fight's replay, when that is clean (`Crocs.gained`).
             Not followed: Dark Contract's bonus, what Dubly and Triply make of a "this brawl" bonus, and what a
             character gains that came out of a Croc inside a Croc (for the next fight).

### TO-037  A knocked-out player's ghost fights without its hero's ability
Rule:        A player knocked out of the game (health 0 or less) still fights, as a ghost: its last board and its
             treasures, but not its hero's ability. A ghost Celestial Tiger doubles none of its treasures; they each
             act once. Its treasures are otherwise unchanged (they all still act; a Mimic still doubles the others:
             hypothesis, no ghost with a Mimic seen). The log shows a ghost by its hero's health at the start of
             the brawl (`CreateCard <Hero> ...:Hero[0] 0/-6`; at exactly 0 the card has no stats at all, as the
             log leaves out 0/0: `...:Hero[0]  Cost:0`).
Evidence:    Sphinx game of 2026-12-10, one opponent with Celestial Tiger (corpus 2026-12-10):
             - fight 7 (round 8), alive at 8 health, Monster Manual: a Wretched Mummy that attacked for 9 died and
               its Last Breath dealt 13, i.e. +4 Attack (the Tiger doubles Monster Manual's +2).
             - fight 14 (round 15), knocked out at -6 since round 11, Monster Manual, Eye of Ares, Merlin's Hat:
               a Mummy that attacked for 17 dealt 19 (+2), a golden one at 48 dealt 100 (2 x 50, +2); Eye of Ares
               gave +5 Attack, not +10, to both sides: the Medusa's Statue went 0/6 -> 5/6, and the ghost's own
               Rotten Appletree (0/18) and Queen of Hearts (1/1) started 5/18 and 6/1.
             Fallen Angel (game of 2026-12-14, same opponent): fight 10 (round 11), alive with 4 Evil and 3 Good,
             +2/+2 on everything, mid-fight summons included (a Papa Bear 8/8 -> 10/16 with Sword of Fire and
             Ice's +6 Health). Fight 14 (round 15), at 0 health (hero card with no stats), 3 Evil and 3 Good: no
             +2/+2 anywhere. Princess Peep started 2/8 (1/1, +6 Health, +1/+1), Echowood 8/2, and the Papa Bear
             came out 20/32 = (8 + Bearstine's 2) x 2 / (8 + 2 + 6) x 2, its Mama 28/40 = (12 + 2) x 2 / (12 + 2
             + 6) x 2. The tracker had missed this ghost (no stats read as unknown health), and the simulator
             added the +2/+2 before Bearstine's doubling: 24/36.
             Celestial Tiger alive on your own side doubles (corpus 2026-12-07 #19-21, 2026-12-09-b #19-22 diverge
             without it: Power Orb, Noble Steed, Spinning Wheel, Fountain of Youth). The only ghost fight in every
             log at hand is fight 14, so the rule for other heroes (Mihri's aura, Sad Dracula attacking first,
             Gandalf's supports, ...) is an extension of it: *hypothesis*.
Confidence:  confirmed for Celestial Tiger and Fallen Angel; hypothesis for every other hero
Validator:   none (fight_replay: 2026-12-10 fight 14 is clean only with it)
Simulator:   matches. The input's `knocked_out: True` (set by sim_input.py from the hero's health) gives the player
             the plain hero (`Player.knocked_out`): no aura, no doubling, no "attack first", no Gandalf. The hero
             id stays in the input and the match file. tests/test_knocked_out.py, test_attack_first.py.

## 5. Buffs and auras

### TO-038  How many times a Support applies: once, plus each source's extras, added
Rule:        A support's bonus is the difference the supporter makes: its stats (with Pup the Magic Dragon's +2/+1;
             not on a Heartwood's permanent start-of-brawl stats, see below),
             the abilities it grants (Riverwish Mermaid's Slay) and the extra triggers it gives (Baba Yaga). It
             applies to a character 1 + (Evil Eye: 1; with a Mimic, 2) + (Empress Pea: 1; golden, 2) times. The
             extras add, they don't multiply. Each application gives the stats once, one copy of each granted
             ability, and its extra triggers: a golden Baba gives 2 extra triggers per application to every Slay
             ability. What a granted ability does later (Riverwish's +1/+1) is not a support bonus. When the
             supporter leaves, every application comes off.
Applies to:  every Support (stat supports, Heartwood Elder, Riverwish Mermaid, Baba Yaga), Evil Eye, Mimic, Empress
             Pea, Pup the Magic Dragon
Evidence:    Pea alone, 2: Player.log 2026-12-08 fight 15 (2 Riverwish copies x (1 + 2 x 2) = 10 slay triggers).
             Plain character with Evil Eye, 2; regular Pea with Evil Eye, 3: Player.log 2026-12-11 fight 16 (a
             golden Baba died: Lancelot lost 12, Pea 18). Regular Pea + Evil Eye, slays: shared log
             ff48249d/s49742a6d3a3879163ae0069b-1 fight 12 (3 golden Riverwish copies x (1 + 3 x 2 + 3 x 1) = 30
             triggers, +60/+60). Golden Pea + Evil Eye, 4: the same log, fight 13 (4 copies x (1 + 4 x 2 + 4 x 2) =
             68 triggers, +136/+136) and fight 14 (a golden Baba under Pup died: Pea lost 32/4 = 4 x 8/1, her
             neighbours 16/2). Mimic: Hatball Fork ("With Mimic, your Supports apply two extra times"; "Pea's ability
             works like an Evil Eye that only affects her"), no log. Empress Pea's ability needs no Horn of Olympus
             (both 2026-12-08 fight 15 and 2026-12-11 fight 16 had none); Hatball's "If you have Horn of Olympus,
             Empress Pea gets double bonuses" is taken as a wording error (decision, 2026-12-11).
Confidence:  confirmed for Evil Eye, Pea and golden Pea, and Pup's +2/+1 per application; hypothesis for Mimic (Evil
             Eye with a Mimic 3; Pea, Evil Eye and a Mimic 4, golden 5)
Validator:   none (fight_replay: the four fights above are clean only with it)
Simulator:   matches. `Support.applications(char)` = 1 + `Player.extra_support_applications` (the treasures'
             `Treasure.extra_support_applications`: Evil Eye `times(1)`) + `Character.extra_support_applications`
             (Pea). One count for stats (`Support.stats_on`), granted abilities and the triggers they give
             (`Support._event_count`). tests/test_supports_and_slay.py.

### TO-043  What a side lends its starting characters is in their stats, conditions on the starting board included
Rule:        A character on the board when the fight starts shows everything lent to it, from both sides. An aura that
             depends on how the player started (Monkey's Paw: fewer than 7; Fallen Angel: three Evil, three Good) is
             lent like any other: a copy or a transform leaves it behind, and what arrives later gets it. A card off
             the board (your hand, what a Captain Croc swallowed) shows what your own side lent it in the shop: not
             the opponent's Eye of Ares, which begins with the fight, and nothing that needs a slot or a row (Sting,
             Sword of Fire and Ice). A hand card counts itself among the characters you start with: with 5 on the
             board it shows the Paw's +5/+5, with 6 it doesn't (it would be the seventh), though those 6 have it.
Applies to:  every aura; Monkey's Paw, Fallen Angel, Eye of Ares, Sword of Fire and Ice in particular
Evidence:    Player-prev.log 2026-12-20. Fight 10: a Baby Bear at 22/22 (Helm 10, Fairy Godmother 4, the Paw 5) was
             slain by a Southern Siren, and both copies were created 13/13; a Time Flies in the hand at 2/2 beside a
             board of 6 was created 2/2 and updated to 7/7. Shops of that game: in all 19 updates that changed a hand
             card by 5/5, it had the 5/5 beside a board of 5 and not beside one of 6. Eye of Ares, the opponent's: corpus 2026-12-10, a Wicked
             Witch 109/64 in the shop started the fight 114/64; corpus 2026-12-07, a Robin Wood 7/10, then 12/10.
             Sword of Fire and Ice: corpus 2026-12-07, a Court Wizard (4/2) at 10/4 in the hand, so no +6 Health.
Confidence:  confirmed for the Paw and for Eye of Ares on the board; hypothesis for Eye of Ares and a copy, a hand card
             or a Croc's (follows from the rule, no log has had them together), and for a hand card under Fallen Angel
Validator:   none (fight_replay: Player-prev.log 2026-12-20 fight 10 is clean only with it)
Simulator:   matches. `count_starting_board` (treasures, heroes), `Player.add_aura(setup=True)`, `Player.aura_stats`,
             `Aura.stats_in_hand`. tests/test_copies_and_tribes.py, test_hand_summons.py, test_captain_croc.py.

- **What a support gives:** TO-038.
- Heartwood Elder ("Treant Support: +2/+2 permanently") is a support by its keyword: back row only (slot 6 gave
  slots 2 and 3), Banner of Command acts on it. It's given once as the brawl starts and kept when the supporter leaves
  (`Support(permanent=True)`): about 45 logged buffs, +2/+2 regular and +4/+4 golden every time. **Pup's +2/+1 is not
  added to it**: under Pup the Magic Dragon a regular Heartwood gave two Soltaks +2/+2 (game.log of 2026-12-14, round
  13; the simulator's +4/+3 diverged). Pup's bonus belongs to what a Support lends while it stands behind
  (`Hero.support_bonus`). Whether Pup also makes a Heartwood lend +2/+1 while it stands behind (taken back when it
  dies), and whether Evil Eye and Empress Pea multiply its buff (the simulator: they do): hypothesis, no log has had
  them together.
- **Conditional auras.** An aura that depends on the character (Slay: Cloak of the Assassin; a tribe) applies exactly
  while the character qualifies. When a character gains or loses an ability or a tribe in place, its player re-checks
  every conditional aura for it at the end of a spawn, of a character leaving the board, and of setup
  (`Player.reevaluate_auras`). Conditional supports (Angry Dwarf, Good Witch, Wicked Witch) aren't re-checked yet.
  When a character arrives, the auras that change tribes (Beauty, Crown of Atlas, Corrupted Heartwood, The World
  Tree) apply to it first, so every support and aura for a tribe sees what it now is (`Player.spawn`), as at setup.
- **Good and Evil.** Beauty ("All your characters are Good. Your abilities that affect Evil characters affect Good
  characters"): every character of Beauty's side is Good and Evil, Neutral and tribeless ones included, those that
  arrive mid-fight too, and Beauty has the last word over Crown of Atlas and Corrupted Heartwood. So each of that
  side's abilities for Good or Evil characters (Shoulder Faeries, Good Boy, Great Pumpkin, Queen of Hearts, Dancing
  Sword, Fountain of Youth, the two Witches, ...) reaches all of its characters. Evidence: the logs show every
  character of a Beauty board, at the start and when it arrives mid-fight, as Good and Evil: Dwarves
  `Subtypes:Good,Dwarf,Evil`, Wizard's Familiar `Good,Animal,Mage,Evil`, Big Pigs, Sporko, Aon, Polywoggle, a Statue
  `Good,Evil` (eight shared Beauty games, saved-logs 2026-12-07 and Player-prev); a Beauty board with Corrupted
  Heartwood shows its Good Treants `Good,Treant,Evil` (shared 2c3b3ed0 -11). Under Beauty a Great Pumpkin summoned a
  Cat where a Neutral Wizard's Familiar had died (shared 0e4ee183 fight 13: replayed with the printed tribes, that
  fight diverged until Beauty covered Neutral characters), and a Pig that an enemy Pigomorph made of a Beauty side's
  Juliet got Good Boy's Last Breath (shared ff48249d s7e9c84 fight 13, which diverged on it before). Without Beauty,
  the Crown makes Animals Good and not Evil (Black Cat `Good,Animal`) and the Heartwood Animals and Treants Evil and
  not Good (Sheep `Animal,Evil`). The opponent's
  abilities: no card in the pool reads an enemy's Good or Evil, so whether they see Beauty's tribes can't show; the
  simulator, like the log, gives the characters the tribes outright. Beauty's Influence (cast mid-fight by a Monster
  Book) changes what the character is by itself, under its side's tribe auras (`Character.change_own_tribes`):
  under Beauty it stays Evil; without, the auras for Evil leave it (hypothesis: no log). Confirmed for Beauty and
  its Neutral characters. Code: `beauty_tribe_shift`; tests/test_good_and_evil.py.
- Jormungand gains once for its own slay, Bad Moon on it or not, and a slay Riverwish gave it is its own
  ("another one of your characters").
- **What a copy takes along** (`Character.own_stats`). Southern Siren's copy: the character without what its own side
  lent it (aura and support stats, and the tribes auras changed, recorded by `Action.tribe_shift`); it then gets its
  new side's auras. An opponent's Sheep, 8/8 under Crown of Atlas, was copied as 7/7; an aura that changes no tribe
  (Trophy Hunter's) takes none away. A hero's aura is lent the same way: a golden Cupid logged 7/31 under Big Bad
  Wolf's +5/+5 and its side's Sword of Fire and Ice (+6 Health) was copied with 20 Health (game.log 2026-12-14 fight
  11). Damage is not copied (Shrivel's loss is not damage, and is: section 6). Own stats below zero stay below zero, shown as 0 Attack and 1 Health, and the
  new side's bonuses add to them: the Cupid, own Attack -10, was still 0 Attack after +9; a golden Medusa, own Health
  1 - 3 = -2, came out 19/1 and then 19/4 under +6 Health (shared game, round 16). Confirmed, two cases (each fight
  replays clean with it, and diverged without). Hypothesis: a copy still below 1 Health after its new side's bonuses
  is a 1 Health character (no log). Polywoggle: the stats it gained itself, and the new card's tribes (a 4/4 under
  Cloak of the Assassin became a 4/8 Riverwish Mermaid). Mirror Mirror: a new 1/1 of the same card (of what it was
  turned into, if it was transformed: section 4) with its own tribes, and its player's "everywhere" bonus for them
  (below). Reduplicator and Phoenix Feather: `Character.copy()`, which keeps what the board lends (a Tweedle Dum keeps
  the stats Tweedle Dee gave it). Tweedle Dee's Dum: the Dee's current stats, lent ones included (corpus fight
  2026-12-07 #22 diverges otherwise). Romeo's Juliet: her own stats (TO-045). Hypothesis: a tribe a character got by
  itself is copied by Mirror Mirror and not by `copy()`.
- **Losing a bonus doesn't hurt.** When a bonus ends (a support's supporter leaves, an aura ends, a temporary buff runs
  out, including the doubled shares Dubly and Empress Pea hold), a damaged character keeps its current health unless
  that is above its new max, which it then equals. A debuff does reduce current health. Evidence: Player.log
  2026-12-09 fight 23 (a Dubly 18/18 hit down to 5 stayed 10/5 when Fanny died) and 37 other rollbacks of damaged
  characters in the corpus. Confirmed. Code: `Action._lose_max_health`, `Action(takes_back=...)`.
- Bearstine doubles a summoned Animal's stats with the board's auras already on it: a golden Time Flies (4/4 in the
  hand) came out 18/12 under Three of Swords (+3 Attack) and Bearstine's own +2/+2: (4+3+2) x 2 / (4+2) x 2.
  Player.log 2026-12-09 fight 28. And an 8/8 Papa Bear in the front row 20/32 = (8+2) x 2 / (8+2+6) x 2, with
  Sword of Fire and Ice's +6 Health (2026-12-14 fight 14, TO-037).
- **What a golden character summons.** A golden summoner's token is not golden unless its text says "Upgraded".
  The game summons the card data's Regular card with golden stats (`SBB_CHARACTER_<X>_GOLDEN`: Sheep, Cat, Evil
  Sheep, Big Pig, Papa Bear, Mama Bear): golden numbers, but not Upgraded, so The Fates' "+3/+3 to Upgraded
  characters" misses it. No summoned Papa or Mama Bear has `Flags:+G` in any log (53 Papas, 10 of them the 8/8
  from a golden Baby Bear; 47 Mamas, 9 of them 12/12); a golden Black Cat's Cats neither. The 8/8 Papa from a
  golden Baby Bear summons the 12/12 Mama, and so does a Southern Siren's copy of it (the copy is the same card):
  2026-12-14 fight 10, where that copy arrived 14/16 = 8/8 + golden Mad Mim's +6 + golden Lady of the Lake's +8,
  without The Fates. The Great Pumpkin, Wombats in Disguise and Polywoggle say "Upgraded": theirs are golden (card
  text; no golden one's summon in the logs yet). Romeo's Juliet and Siren's copies keep the golden flag of the
  character they bring back. Confirmed for the Bears (log flags), card data for the rest. Simulator:
  SBB_CHARACTER_PAPABEAR_GOLDEN / MAMABEAR_GOLDEN; tests/interactions/test_golden_summons.py.
- **What Dubly multiplies** ("Double bonuses to my Attack and Health", Triply: triple): every amount given to its
  stats, a debuff's too, despite "bonuses" in the text. A regular enemy Robin Wood's -7 Attack took a Dubly 52/72 to
  38/72, the only change in that update (Player.log 2026-12-24 fight 35). The record files (data-sources.md section 2)
  have seven more, back to 2026-11-22, all multiplied: Dubly 36/20 -> 22/20 and 12/12 -> 0/12, Triply -21 five times
  (28/19 -> 7/19). No log has a golden Robin Wood on one. This disproves Hatball's ruling ("Dubly
  doesn't double debuffs, such as the -7 Attack from an enemy Robin Wood"), which the simulator had followed without a
  log. A stat reduced *to* 1 is 1 (`sets`): a Dubly 62/62 attacking a Rotten Appletree was 62/1, not killed (Player.log
  2026-12-09 fight 28; the game deals that as damage, `ActionDealDamage 61`); hypothesis for Poison Apple and Fog.
  Hypothesis: Shrivel gives a Dubly -24/-24 (golden Triply -36/-36).
- **What a bonus is** (`OnBuff.bonuses`), for Burn
  Beard ("Bonuses to my Attack also add to my Health", golden: double), Echowood and Dubly's multiplied share. A gain is a bonus, whatever its
  duration (Support, aura, "this brawl", permanent: Angry's this-brawl +2/+2 made a Triply +6/+6). A bonus ending
  (`takes_back`) takes back what it gave, the multiplied share too: a Triply lost 48 = 3 x 16 when Pigomorph took
  the Fanny supporting it (Player.log 2026-12-09 fight 32); a Burn Beard went 32/50 -> 28/46 when the Sporko (+4
  Attack Support) behind it died, and a damaged one 110/111 (max 126) -> 106/111 (two shared games' logs, rounds 13
  and 14). A debuff is not a bonus, nor its end: Shrivel took a Burn Beard 27/63 -> 15/51. Echowood copies only bonuses gained and never gives them back.
- **Mimic and Celestial Tiger.** A Mimic doubles every other treasure; Celestial Tiger (`SBB_HERO_THECOLLECTOR`)
  doubles its player's level 2 and 3 treasures ("Double the abilities of your level 2 and 3 treasures"; no treasure is
  level 1), everything each does: Monster Manual's +2 is +4 (2026-12-10 fight 7). Not on a ghost (TO-037). A
  treasure does its effect 1 + (Mimic) + (Tiger) times, in one place: `Treasure.times()`. Hypothesis: the doublings
  add (both give 3); no log has had both. Hypothesis: a doubled Eye of Ares ("BOTH player's characters have +5
  Attack") gives +10 to the other side too, as the simulator does; no log has had it with a living Tiger. Summoning
  Portal with a Mimic gives +3 per count in the simulator where the card text suggests +4: hypothesis, no log.
- **"This brawl" is kept within the brawl.** A "this brawl" bonus (Good Boy, Jack's Jumping Beans, Jormungand, Oni
  Tyrant, Spear of Achilles, Shrivel, ...) behaves like a permanent one for the rest of the fight, through a Phoenix
  Feather return too: a Nian died 36/25 with Good Boy's this-brawl bonus and came back 36/25; a Hercules with Jack's
  Jumping Beans' and Good Boy's came back 61/88 (a shared game's log, rounds 12 and 13: both diverge if those bonuses
  are taken off on the return). Hatball: Southern Siren's copy keeps this-brawl bonuses. The two differ only after
  the brawl (Kidnap copies permanent bonuses only; the shop), outside the simulator. So the simulator's `temp`
  (`Action.temp`) is not "this brawl": it means lent by the board (auras, Supports), taken off when the character
  comes onto a board again (`Player.spawn`) and lent again there. "This brawl" effects use `temp=False`. The log
  shows only the new stats.

- **Abilities from the board.** A character's player-level ability (Bearstine, Hungry Hippocampus, Aon, Wizard's
  Familiar, Spell Weaver, Scion of the Storm, Robin Wood, ...) works only while the character is on the board: not
  after it died or was transformed, not while it waits in the hand, not if its summon found no room. Likely (played
  fights, SBBBattleSim 89f75c0). Something a character sets up for after it has gone (Romeo's Last Breath waiting for
  Juliet) is registered with `board_only=False`; every character registering on its player must say which.
- **Quests.** A quest is the card's `Counter:`, not the card: a character has one while the log shows a counter above
  0 (`Character.quest_active`). A golden made by tripling carries none (no `Counter:` on 150 golden Brave Princess,
  97 Cinder-Ella, 215 Lancelot, 63 Nutcracker lines in our logs), so it progresses nothing; a golden offered in the
  shop still has one (`Flags:+G Counter:3` on a Brave Princess, `Counter:4` on Nutcrackers, Hercules `Counter:100`)
  and progresses it (likely: no fight of one logged). A completed quest stops counting. Lancelot progresses at most
  once per brawl. Hercules' quest counts the damage he deals. Lancelot's counts what he gains while he dies, too: one that
  slayed and died in the same attack finished his quest (2026-12-16 fight 24).
  The quest is only the progress: the card's own ability works with or without one. Brave Princess ("Quest: I
  **Slay** 3 enemies") is a Slay character golden or not: her kill plays `FX_GENERIC_SLAY_ROYAL` (the Slay effect of
  a Royal, as Ogre Princess's and Lancelot's do) and Bad Moon gives her +1/+2 per trigger. Confirmed: a golden Brave
  Princess under Celestial Tiger got four +1/+2 on a kill with Riverwish's Slay too (2026-12-14 game.log fights 23
  and 24), and an opponent's golden one got one +1/+2 from Bad Moon (shared cc1c4146 s59c1807d fight 7). The
  simulator used to take "golden" for "no quest" and dropped her Slay with it (so Bad Moon, Cloak of the Assassin
  and Baba Yaga missed her). Whether a regular Brave Princess keeps Slay after completing her quest: hypothesis
  (the simulator says yes).

- **Your own hand is shown with the board's auras in its stats.** A card in the local player's hand carries what
  the board lends it at that moment: a Time Flies shows 5/5 in the hand when a Power Orb or Moonsong Horn lends +3/+3,
  and arrives 5/5, not 8/8. The simulator reads hand cards as shown (`Player.work_out_own_stats` takes the lent
  stats back off, then the board lends them again on arrival, so an aura that has gone by then, or a source that
  died, is right). Position-based auras (Sting) are not in the shown stats, nor the opponent's; one that
  counts your characters counts the card too (Monkey's Paw: TO-043). A tribe-changing aura (The World Tree:
  "your characters count as all types") is in the shown card's tribes, which is why a hand Time Flies is Good for
  Fairy Godmother. Cards a fight revealed of an opponent's hand are their own stats (`own_stats`), nothing lent.
  Evidence: the Time Flies fights of Player.log 2026-12-16 (World Tree, Godmother, Moonsong Horn; corpus
  2026-12-16). Likely. Code: `Player.__init__` (`own_stats` marks the other kind), test_hand_summons.py.

- **Which hand card comes out first.** The one that has been in the hand longest, not the leftmost and not a golden one
  first. Two sightings: a Time Flies taken off the board into hand slot 2 came out before the one bought into slot 1
  (corpus 2026-12-16); a regular one in slot 4 came out before a golden one in slot 1 that had been merged after it
  arrived (croc-bait-eleven fight 14). Likely.
  The tracker also follows a card moved from the board (or shop) into the hand: the game only sends the move
  (`HandTracker`; a card taken back off the board used to vanish). A hand holds 4 cards, and each shop phase lists it
  anew: a card that isn't listed then has left unseen (data-sources.md, *Your own hand on the fight board*). The simulator
  takes the hand in the order it is given for Time Flies, and its slots for Mordred, whose card is chosen by place.

- **What a fight reveals of an opponent's hand.** The log never shows an opponent's hand; a fight shows a card
  that comes out of it: one that summons itself (Time Flies) or the one Mordred summons. It is created with the stats
  it had in the hand (it may have been buffed in the shop); what the board adds comes as an update after it (Mordred
  brought out a golden Southern Siren at 20/20, then 30/20 with Boom Hilda's support: Player.log 2026-12-21, round
  13). What says it came from the hand is what caused the arrival, not which card it is: a Time Flies can also be a
  copy (Southern Siren's Slay, seen: same log, round 10; Mirror Mirror, Phoenix Feather, Reduplicator), a random
  summon (Wombats in Disguise, Trojan Donkey), a Polywoggle's transform, or what a Captain Croc held (seen). How the
  log tells them apart: data-sources.md, *Where a new character came from*. The first card the fight took is the
  leftmost. Seeing a golden one implies its three regular copies were merged away. The card is still in the hand
  after the fight (seen for Time Flies; hypothesis for Mordred's card, no log has a second fight against one). The
  tracker uses this in Fight Replay and in the after-fight re-run and later fights of the game (`FightArrivals`,
  `RevealedHands`), until one more of the card is on that player's board, or a fight shows it is gone.
  What an earlier fight showed is only a guess about the next one, for the odds before and during it: the player may
  have sold the card since. A fight settles it. Every Time Flies in the hand answers a death while there is room
  (TO-042), so when a character of theirs died, a slot was left free and none came out, there was none. Fight Replay
  and the odds after the fight therefore use exactly the cards that came out, never an assumed one (Player.log
  2026-12-23, one opponent: two came out in round 8, and none in rounds 13, 16, 17 and 18, each with several deaths;
  the tracker still assumed both, so the four replays summoned them). In your own fights, where the log shows the
  hand, every Time Flies came out in all 19 corpus fights that had such a death. A Captain Croc from a hand is not used: what
  it holds isn't known. What an
  opponent's Captain Croc swallowed is likewise only known from its Last Breath (yours from the Croc Bait cast:
  TO-035). Hypothesis apart from the stats, which the log shows.

- **"Everywhere" bonuses are the player's.** "Give all your Monsters everywhere +1 Attack permanently" (The
  Chupacabra's Slay, golden +2) and "... all your Puff Puffs everywhere +1/+1" (Puff Puff's and Baby Puff Puff's Last
  Breath, golden +2/+2) give the characters on the board their share as a buff, and the game keeps the bonus on the
  player: it stays when the card that gave it is gone, and every new card of the tribe the player gets later comes
  with it, in the same fight and after it. The tribes that count are those the card has on that side: beside The World
  Tree every new card is a Puff Puff and a Monster too (2026-12-22 rounds 17 and 18: a Baby Bear's and a Doombreath's
  copies came 2/2 bigger, and 4/4 a round later, after two more Puff Puffs' Last Breaths). A Mirror Mirror
  copy is the card's 1/1 plus the bonus, then the board's supports and auras. The bonus is the new card's own stats,
  not a gain: Echowood doesn't share it (it shared Boom Hilda's +10 support on the same copy). Evidence: Player.log 2026-12-10 (fixture 2026-12-10-sphinx), one opponent:
  round 11, their Chupacabra slew once; rounds 16 and 17, no Chupacabra, and each of eight Mirror Mirror copies of
  Monsters (Medusa, Nian, Monster Book, Shadow Assassin) came out 1/1 then +6 Attack, +10 more in the slots Boom
  Hilda supports, while their golden Echowood gained 2 x 10. A copy of a card with no bonus came out 1/1 (corpus
  2026-12-07 fight 11, an Ogre Princess). Likely for Monsters; hypothesis: Puff Puffs alike (card text), "Puff Puffs"
  meaning the tribe (Baby Puff Puff's grows Puff Puff's), a golden new card getting the bonus once, and whether the
  shop's cards show it (2026-12-07 game 3: after one slay every Monster in your shop came with +1 Attack; game 2:
  after a golden one's slay, none did).
  The log never says how big a bonus is, and a board can't tell it from what else its characters gained (a spell,
  Darkwood Creeper, their own slays), so the simulator takes it as an input (`everywhere`, by tribe; none by
  default) and the tracker learns it from a fight: a new card that came out bigger than the simulator made it, by a
  whole number of the effect's steps (Monsters Attack only, Puff Puffs both alike), shows what the simulator lacked
  (`fight_replay.everywhere_shown`). That fight is replayed with it (the after-fight re-run), and later fights of
  that player start with it, grown by what the fights' own effects added (`log_parser.EverywhereBonuses`). Your own
  bonus is knowable in full (every effect that grows it plays in one of your fights) and is followed the same way.
  Code: `Player.everywhere_stats`, `Character.new`.

## 6. Random choices

### TO-032  "Your weakest / strongest character": lowest / highest Attack, then cheapest / dearest
Rule:        Ties in both Attack and cost are random. Used by Helm of the Ugly Gosling and Robin Wood
             (`utils.stat_extreme_characters`).
Evidence:    Helm chose Baby Root (cost 2) over Soltak Ancient (4) and Rotten Appletree (5), all at 0 Attack; Robin
             Wood debuffed a cost-6 Jormungand over a cost-2 Frog Prince at 20 Attack (2026-12-07 fight 9). By
             Attack, not Health: Robin's buff went to the lowest Attack in 109 of 109 logged buffs (65 of them not
             the lowest Health), the Helm's in 51 of 51, Robin's debuff to the highest Attack in 98 of 98.
Confidence:  likely
Validator:   none
Simulator:   matches

- A tie in Attack and cost for Helm or Robin Wood: random.
- Pigomorph's target: random ("a random enemy"). The log names the pick as the source of its `FX_UNIQUE_PIGOMORPH`
  line, which is how the replay steers it.
- Toil and Trouble's two targets: random. The log names both on its one `FX_UNIQUE_TOILANDTROUBLE` line, which is how
  the replay steers them.
- Fireball's front-row pick: random. The `FX_UNIQUE_FIREBALL` line names the pick first, then the characters behind it
  (5 of 5 casts in the logs). Only the pick is steered in a replay (`fight_replay._PICKS_NAMED_FIRST`).
- "Reduce a stat to 1" (Poison Apple and Rotten Appletree for Health, Fog for Attack): the stat as it is *now* becomes 1,
  damage already taken and buffs included (2026-12-10 log: Scion of the Storm 238/213, hit for 10, Poison Apple leaves
  it 238/1). For Health the damage goes too: every hit on a hurt character drops the damage bracket (Tweedle Dee
  55/14(-27) -> 55/1, 7 of 7 in the corpus), and max Health is 1: that Dee, golden, then died and made a 2/110 Dum
  (2026-12-11-b fight 14). Later buffs add to the 1 (27/1 -> 28/2 -> 29/3). A bonus the character already had that
  ends afterwards differs by card. Rotten Appletree: it comes off the 1 and can kill (a Court Wizard 81/1 lost Fairy
  Godmother's +4/+4: 77/-3, dead; 2026-12-16 fight 29). Poison Apple ("this brawl"): Health stays 1 (The Nutcracker
  4/1 lost a Lady of the Lake's +4 Health and stayed 4/1; 2026-12-14 fight 9). Hypothesis: the card makes the
  difference, not Support vs aura (no log has the other pairings). Code: `Character.reduce_health_to_one`. The
  Southern Siren copy below shows the same "stats below 1" display: a copy of a golden Medusa that an Appletree had
  left 25/1, with +3 Health lent by her side's Easter Egg, came out 19/1 and then 19/4 under its new side's Sword of
  Fire and Ice (+6 Health): its own Health was 1 - 3 = -2, shown as 1 until the Sword's +6 (shared game, round 16).
- Shrivel ("-12/-12 this brawl"): a debuff to Attack and max Health. A heal doesn't give the Health back, a copy takes
  the loss along, and a Last Breath that reads "my Health" reads the lowered one: a golden Good Boy 17/23, Shrivelled to
  5/11, gives +10/+22. Source: the game's developers, 2026-12-30 (their example), who called the old behaviour a bug
  and fixed it; no log has a Shrivel since. Before the fix the -12 was taken off current Health only and counted as
  damage (`0/19(-12)`, no `ActionDealDamage`), so max Health stayed. Two corpus fights depend on the old behaviour and
  replay under it (`old_rules.SHRIVEL_IS_DAMAGE`): 2026-12-14 fight 11 (a Southern Siren's copy of a Shrivelled
  golden Cupid kept her Health) and 2026-12-23 fight 17 (that Good Boy gave +10/+46). A character that arrives again with no Health left (a Siren's copy,
  a Phoenix Feather return) has 1: hypothesis, no log. Code: `SBB_SPELL_ENFEEBLEMENT`,
  `Character.stand_with_one_health`.
- The Great Pumpkin's picks: see section 4.
- Everything else the replay can't match to the log is listed per fight as "left to chance".

## 7. End of fight

Damage to the loser is the winner's hero level plus 1 per character (3 if golden); a draw deals none. The last fight of
a game has a result line too (`ActionBrawlComplete`, checked 2026-12-08).

## 8. Card-specific exceptions

| Card | Rule it bends | Detail |
|---|---|---|
| Princess Peep (and any Trophy Hunter slay Last Breath) | TO-008, TO-009 | Last Breath before the watchers: TO-010 |
| Three Big Pigs | TO-040 c (and b) | Its Last Breath plays after every other summoning Last Breath of the step, whatever the slots and sides: TO-040 a |

## Finding more rules

`tools/trigger_order.py LOG... --discover --min 5` lists every pair of sources (a card's effect, a death, an arrival)
that shared steps and whether they always came in one order. A pair that always does is a candidate rule; one that
comes in both orders depends on something else. Turn a candidate into a rule with a `@rule` in
`sbbtracker/trigger_order.py` and a section here, then `--update-doc`.
