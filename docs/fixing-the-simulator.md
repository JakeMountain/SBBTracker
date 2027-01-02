# Fixing the simulator

How to fix the simulator when it gets a fight wrong. It is written for Claude and other contributors. Read it
before you start a simulator fix, along with [combat-trigger-order.md](combat-trigger-order.md), which says in what
order a fight's triggers happen.

The simulator is the Rust engine in `sbbtracker/SBBBattleSim/rust`; its [README](../sbbtracker/SBBBattleSim/rust/README.md)
says where things are and how to add a card. Until January 2027 it was the Python package `sbbbattlesim` next to it, which
now only sets up the boards of the rule tests. Never fix anything there.

## The principle

A fight where the simulator disagrees with the game tells you that the simulator's model of some *mechanic* is
wrong. One card on one board is just where it showed. The job is to find which mechanic is wrong and fix that.
Getting this one board to come out right is a side effect.

The failure mode this guide exists to prevent:

1. A fight diverges.
2. The cause is found in one card's file.
3. A special case is added (a new flag, a new rule bit, an `if u.card == ...`) that makes this board come out right.
4. A test is written that rebuilds exactly this board and asserts the new numbers.

Every step of that looks reasonable, and the result is still bad. The special case usually means that a shared
concept (what a "support buff" is, what "lent" stats are, when an aura recomputes) was wrong or vague. That concept
is still wrong for every other card that uses it. The test locks in the patch, not the rule, so it can't catch the
next card that hits the same flaw. After twenty such fixes the simulator is a pile of exceptions that nobody can
reason about.

## The questions to answer before writing code

Take every card and every mechanic involved in the divergence. For an Empress Pea + support + slay divergence that
means:

1. **How does Empress Pea work?** Her card text, golden and not (look it up with `venv/Scripts/python tools/card.py
   "empress pea"`, which prints the card text and Hatball Fork's rulings). What exactly does she double: a support's
   stats, its granted abilities, both? Does "support" mean "a card with the Support keyword", or "anything a
   supporting card gives"?
2. **How do supports work?** Who counts as supported (positions, Banner of Command)? What happens when a supporter
   or the supported character moves, dies or is replaced? Are a support's stats and its granted abilities two
   different things in the game? Are they in the simulator?
3. **How do slay and slay triggers work?** What counts as a slay? What does Cloak of the Assassin or Bad Moon add?
   When a slay grants stats, is that a support buff, a slay reward, or something else, and does the game ever treat
   it differently?
4. **Apply 1-3 to this board.** Write down, before you look at the log again, what your understanding predicts the
   game did. Then compare it with the log:
   - **Prediction matches the game, the simulator doesn't:** the simulator implements a mechanic differently from
     how you understand it. Find where, and check that the difference doesn't also affect other cards (below).
   - **Prediction doesn't match the game:** your understanding of a mechanic is wrong. That is the real finding.
     Work out which of 1-3 was wrong, correct it, write it down (below), and only then fix the code.

**How that example came out** (Player.log of 2026-12-08, fight 15, round 16). An Empress Pea, supported by a
Riverwish Mermaid and a golden Baba Yaga, with Bad Moon and Jormungand on the board, killed a Shadow Assassin:

- *Card text:* Pea gets "double bonuses from Supports". Riverwish's support gives "Slay: +1/+1". Golden Baba Yaga
  triples Slay abilities, which is two extra triggers each.
- *Prediction:* the bonus Riverwish gives is the Slay ability, so Pea gets it twice. Golden Baba's bonus is two extra
  triggers per Slay ability, so Pea gets four extra, five in all. Each trigger's +1/+1 is the ability's own effect,
  not a support bonus, so it isn't doubled. That makes 2 × 5 = 10 triggers, each giving +1/+1, plus Bad Moon's
  +1/+2 and Jormungand's +20/+20.
- *Log:* 10 Slay effects, ten +1/+1, ten +1/+2 from Bad Moon, ten +20/+20 on Jormungand. That matches the
  prediction, so the game has no bug here.
- *Old simulator (the Python one):* 3 triggers, each +1/+1 doubled again to +2/+2. Pea's ability wasn't doubled. Her stat-doubling
  fired on each trigger instead, because Riverwish's slay reward was tagged `SUPPORT_BUFF`. That tag means "a
  support's stat bonus", and it's the tag Pea's doubling reads. The fix (SBBBattleSim#16) gave the reward its own
  tag and let `Support` give its ability more than once.
- *The general rule:* a Support *applies* to a character some number of times, and each application gives the whole
  difference the support makes: its stats (+3), the extra triggers it gives (+2), and the abilities it grants (1).
  Pea adds one application (golden: two), so here she got two: +6, +4, 2 copies. What those abilities do later is not
  a support bonus.
- *Later* (2026-12-11): the same rule, taken further. Evil Eye also adds an application, and the extras add rather
  than multiply: regular Pea with Evil Eye gets 3, golden 4. The simulator had multiplied them (4 and 6), and four
  fights where a supporter of Pea died or she slayed diverged until it counted one number of applications for
  stats, granted abilities and Baba Yaga's triggers alike ([TO-038](combat-trigger-order.md)). This fight still
  comes out at 10 triggers: 2 copies × (1 + 2 × 2).

Answer each question from evidence in this order: real logs (`tools/fight_replay.py`, `tools/trigger_order.py`),
the trigger-order reference, card text, then player knowledge. Say which one each answer rests on. "Hypothesis" is a
fine answer, but write it down as one.

Then answer the same questions about the simulator: which function of `combat/mod.rs` (when), which arms (what) and which
step of `kit::start_step` or `kit::death_step` (in which order) implement each mechanic, and which other code reads them.
In this codebase a mechanic is rarely in one place. What a character has of its own (`attack`, `health`) is kept apart from
what its board lends it (`aura_attack`, `aura_health`, lent types and keywords): copies, transforms and Last Breaths each
take one or both along. The `rule::` bits in `characters.rs` say which cards make the rest of a fight behave differently.

## Where the flaw lives

When you know what's wrong, decide what level it is at:

| Level | Looks like | Fix |
|---|---|---|
| **Card** | One card's numbers, text or golden multiplier are wrong, and nothing else reads that card's behaviour. | Fix the card. |
| **Mechanic** | A concept several cards share is modelled wrongly or loosely: what a support gives, what a copy takes along, which tribe a character has mid-fight, what an `ActionReason` means. | Fix the concept in the shared code, then move each card that uses it onto the fix. |
| **Engine** | Order, timing or state across the whole fight: when auras recompute, when deaths resolve, slots freeing, the event stack. | Change the rule in [combat-trigger-order.md](combat-trigger-order.md) first, then the engine. |

An engine-level example: Good Boy's Last Breath reaching a Time Flies that his own death brought out of the hand was
first fixed by changing Good Boy's priority whenever a Time Flies was in hand. That's really a death-ordering rule:
a hand summon arrives after Last Breaths that summon and before every other Last Breath (TO-022). It now
lives where deaths are played (`play_deaths`), and every Last Breath of that kind follows it, on both sides.

Most bugs that look like card bugs are mechanic bugs. Warning signs that you are about to patch a mechanic bug as if
it were a card bug:

- You're adding a flag, a field on `Unit` or a `rule::` bit so that *one* card can be told apart from others that share a
  concept. Ask what the concept was supposed to mean and whether the other cards using it fit that meaning. (A bit that
  several cards could have is this codebase's convention and fine.)
- You're naming a card (`C_...`, `T_...`) in `mod.rs`, or in another card's arm. The interaction between two cards belongs
  to the mechanic they share (slay), not to either card. `kit.rs` is the one place for cards that change the rules.
- There's a `TODO` or "this probably doesn't work with X" next to the code you're changing. Someone already saw the flaw
  and patched around it.
- You're copying logic from another card's arm. Move it to shared code instead, as `Unit::as_kept`, `exact_copy` and
  `alive_again` are for the cards that copy, transform or bring back a character. Check that the shared idea really fits
  each card: the Reduplicator's copy stays on the same board, so it keeps what that board gave it.

A special case is sometimes right: the game has card-specific exceptions too. When it is, say in a comment what game
behaviour it models and why the general rule doesn't cover it.

## When the game changes a rule

The simulator follows the game as it is now. Fights played before a change would then look like simulator mistakes, so
the old behaviour is kept for them: name it in `old_rule` (`combat/mod.rs`), branch on the side's `old_rules` where the
rule lives, and add it to `fight_replay.OLD_RULES` (the card whose fights it can touch, and what it did in words). A fight
that diverges is tried again under those rules and, if that matches the log, is shown as played before the change.

This is only for the game changing (its developers said so, or the same setup behaves differently from some date on).
A rule the simulator had wrong is fixed, not kept.

## Sweep for the rest of the family

Once you know which mechanic was wrong, find every other card it touches *before* you decide the fix is done:

- `grep` the engine for the function, field, `rule::` bit or step you changed, and for the cards that read it. Each hit is either fixed by your change, unaffected (say why), or a new bug.
- Think about the game's other cards with the same keyword or shape. A support bug: every support, Banner of
  Command, and every card that reacts to being supported. A slay bug: every slay, Cloak of the Assassin, Bad Moon,
  Baba Yaga. An aura bug: every aura, and characters that arrive, leave or are copied mid-fight. A tribe bug: every
  tribe-changing effect and every tribal check. A copy or transform bug: every copy, transform and summon of an
  existing character.
- Fix the family in the same change if the fix is the same. List what you checked and left alone in the PR.

## Tests: the rule, not the board

A test should state a rule of the game and check that the simulator follows it. A good test for a mechanic fix:

- **Is named after the rule.** `test_a_copy_leaves_behind_the_auras_its_side_lent_it` says what the
  game does. `test_siren_crown_fight_17` says where a bug was found.
- **Is about the smallest board that shows the rule**, with filler characters where the rule doesn't care what's
  there.
- **Covers the family, not just the card that diverged.** Parametrize over the cards that share the mechanic
  (several supports, several slays, golden and not) so the next card in the family is covered too.
- **Asserts what the game shows** (attack, health, tribes, who's on the board, who died), not the simulator's
  internals. A check of how the engine got there breaks when the implementation is cleaned up and passes when the
  game behaviour is wrong in a new way.
- **Includes the real fight when you have one.** A replayed log or saved `.sbbfight`
  (see [CONTRIBUTING](../CONTRIBUTING.md), *Watching a fight, and turning it into a test*) keeps the original case
  checked. It's in addition to the rule tests, not instead of them.

If you can't write the test without naming the exact board that diverged, you probably haven't found the rule yet.

The tests are in `sbbtracker/SBBBattleSim/tests`, in Python: they make two players, `fight(...)`, and look at the players
afterwards. The Rust engine plays the fight, so build it after every change (`tools/build_engine.py`; `validate.sh` does).

Two things that catch people out. A board's stats are those the game shows, with supports and auras already in them, so
those don't add stats at setup: a test of a support's stats needs the supporter to arrive mid-fight. And the replay
corpus is also evidence. If changing a card makes a clean corpus fight diverge, the game disagrees with the change.
That's how the Tweedle Dee and Romeo "double counts" turned out to be what the game does.

The game's server can also change, with no new client version and no notice: Romeo's did in December 2026 (TO-045).
Suspect that when two fights contradict each other on the same card, and settle it by date: the record files on this
machine (data-sources.md section 2, `parsers/record_actions.py`) hold every game played, with what each summon came
out as. The simulator follows the game as it is now; older fights that then diverge stay in the corpus, listed in the
rule.

## Card data

The engine's card database (`rust/fight/src/card_table.rs`: tribes, keywords, level, cost, base stats, whether random summons
can pick a card) is generated from `assets/CardFile.txt` by `rust/tools/gen_cards.py`. Run it after changing the card file;
`tests/test_card_coverage.py` fails when it is out of date, or when a card in the pool isn't played in fights.

## Check the whole simulator, not just the fight you fixed

- `tests/test_replay_corpus.py` (or `tools/replay_corpus.py` for the full list) replays every fight in the corpus,
  `tests/fixtures/logs/corpus`, in a few seconds. No fight that was clean may regress. When you improve fights,
  run `tools/replay_corpus.py --update` and commit the new baseline. When you add a log that shows a bug, add its
  fixture to the corpus (`tools/make_fixture_log.py`, then read it for anything identifying).
- `tools/fight_replay.py` over every log you have, before and after. The fixed fight should now be clean, and no
  fight that was clean should now diverge. A mechanic fix often cleans up fights you weren't looking at; that
  supports your diagnosis.
- `tools/simcheck` (`check.py` and `cmp.py`) to see which fights' results changed, and by how much their odds did. Every
  fight whose odds moved (a |z| over 3) should involve the mechanic you changed. A change you can't explain is a bug.
- `tools/sim_accuracy.py`'s Brier score before and after, if you have logs.
- `tools/trigger_order.py` if you touched order.

## Write down what you learned

What you learned about how the game works is worth more than the fix. Put it where the next person will find it:

- An order: a rule in [combat-trigger-order.md](combat-trigger-order.md), with its evidence. When a real fight
  proves a rule there wrong, correct it.
- How a mechanic works (what supports give, what a copy keeps): a docstring on the shared code that implements it,
  saying what game behaviour it models.
- What you checked during the sweep and left alone, and why: the PR description.

## Working with agents

In Claude Code, the `sim-fix` skill ([.claude/skills/sim-fix](../.claude/skills/sim-fix/SKILL.md)) runs this
pipeline as the coordinator: worktree setup, the scout and fixer prompts, the checks on a fixer's work, corpus and PRs.

What worked best in trials on real divergences (2026-12-10, four bugs, Haiku, Sonnet and Opus compared, cost weighted by
model price):

1. **Coordinator** (a short, fresh session per game): replay the game (`tools/fight_replay.py <log>`), group the
   diverging fights by mechanic, make a simulator worktree and a tracker worktree per group.
2. **Scout** (a cheap model, one per group, in parallel): writes an evidence packet following
   [simfix/scout.md](simfix/scout.md): the exact divergence, every instance in the logs, card text, candidate causes
   ruled in or out, a probe (replay with one input changed). It changes no code. It costs about 3% of a fixer and
   found the root cause every time, including where a mid-size model fixing alone did not.
3. **Fixer** (the strongest model, one per packet): follows [simfix/fixer.md](simfix/fixer.md) from the packet,
   spot-checks it, fixes at the right level, sweeps the family, writes the tests and the docs, commits.
4. **Coordinator**: validates (`tools/simfix/validate.sh`), adds the real fights to the corpus, opens the PRs.

A separate review round-trip cost nearly as much as the fixer itself and caught nothing the strongest fixer missed,
so it isn't part of the default. Give every fixer a tracker worktree too: three of the four bugs involved what the
tracker sends the simulator. Hidden state an opponent carries (an "everywhere" bonus, cards in hand) is learned from
what a fight shows, never guessed from the starting board.

## Checklist

1. Reproduce the divergence (`tools/fight_replay.py --fight N`) and read the log around it.
2. List each card and mechanic involved. For each, write down how it works in the game and how the simulator models
   it, with sources.
3. Predict the game's result from that understanding. Compare it with the log. If they differ, your understanding is
   the bug: fix it first.
4. Decide the level: card, mechanic or engine.
5. Sweep the family of cards that share the mechanic.
6. Fix at that level, and remove the special cases it makes unnecessary.
7. Test the rule, across the family, with outcomes, plus the real fight if you have it.
8. Replay all logs, run simcheck, explain every changed result (`tools/simfix/validate.sh` does all of it).
9. Update the trigger-order reference and the docs on the shared code.
