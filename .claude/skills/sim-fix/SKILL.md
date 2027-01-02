---
name: sim-fix
description: Fix the SBBBattleSim combat simulator when it disagrees with a real Storybook Brawl fight, following this repo's method (find the wrong mechanic, not the one board) and its scout → fixer agent pipeline. Use whenever the user reports or pastes a simulator divergence, a Fight Replay "Report", a game log (Player.log, Player-prev.log, a saved or shared log) with fights the sim got wrong, odds that looked wrong for a fight, "replay my last game", "the sim got X wrong", "fix the divergences", or wants a card's combat behaviour corrected in the simulator — even when they don't say "simulator" or "divergence".
---

# Fixing the simulator

The method lives in the repo and is the source of truth; this skill is the runbook that drives it. Read these
before touching simulator code (they are maintained; don't work from memory of them):

- `docs/fixing-the-simulator.md` — the principle, the questions to answer, levels (card / mechanic / engine), the
  family sweep, how to test, how to validate, the checklist. **Read it in full every time.**
- `sbbtracker/SBBBattleSim/rust/README.md` — where things are in the simulator (the Rust engine) and how to add a card. The
  Python package `sbbbattlesim` beside it is no longer the simulator: never fix anything there.
- `docs/combat-trigger-order.md` — the order rules (TO-ids). Large: grep it for card names, keywords, TO-ids.
- `docs/simfix/scout.md` and `docs/simfix/fixer.md` — the briefs agents get in the pipeline below.
- `tools/simfix/validate.sh` — builds the engine and runs all validation in one command (under a minute, checks in parallel; needs Rust).

Why this matters: a divergence means the simulator's model of some *mechanic* is wrong. A flag, a new
rule bit or an `if card == ...` plus a test that rebuilds the exact board makes one fight pass and leaves the
mechanic wrong for every other card that shares it. Avoiding that is the whole point of the method.

## Pick the mode

- **One divergence, or a pasted Fight Replay report** → fix it yourself: follow the guide's checklist directly,
  in a worktree pair (below). Using the scout first is still worth it if the cause isn't obvious after a quick look.
- **A whole game or log with several divergences**, or the user says "fix this game" → run the pipeline. In trials
  (2026-12) a cheap scout plus a strong fixer found every root cause at about a third of the cost of a strong model
  alone, and beat a mid-size model fixing alone. A separate review round-trip cost almost as much as the fixer and
  caught nothing, so it's not part of the default.

Compare costs by model-weighted price, not raw tokens (Opus 1, Sonnet 0.5, Haiku 0.025).

## Pipeline (you are the coordinator)

### 1. Find and replay the log

Logs: `%USERPROFILE%/AppData/LocalLow/Good Luck Games/Storybook Brawl/Player.log` (current game) and
`Player-prev.log` (previous), `%APPDATA%/SBBTracker/saved-logs/*.log`, or a path the user gives. Copy the log to the
scratchpad so it doesn't change under you, then:

```
venv/Scripts/python tools/fight_replay.py <log> | grep -E "diverged|fights:"
venv/Scripts/python tools/fight_replay.py <log> --fight N | head -8   # the first divergence, enough to group
```

Keep your own reading shallow: everything you print stays in your context for the whole run. List only the newest few
logs (`ls -t | head`), and leave the whole fight and the briefs to the agents. "The latest replays" means Player.log and
Player-prev.log. If a simfix PR is open, replay the log on its branch too, in case it already fixes some of them.

### 2. Group the diverging fights by mechanic

Group by the likely shared cause (same card family, same shape of error, same step type), not by fight. Fights
that are only "left to chance" or note-only aren't divergences. One group = one scout + one fixer = one
branch pair. When unsure whether two fights share a cause, scout them separately (scouts are cheap) and decide again
from the packets, before any fixer starts (step 4).

### 3. A worktree pair per fixer

Make these once the packets are in: scouts only read and use the main checkout. Each fixer gets a tracker worktree with its own simulator branch inside it. About three of every four past bugs
involved what the tracker sends the simulator, so fixers always get both. Run each as a separate command (no `cd`,
no `&&` chains: each prompts the user):

```
git -C <repo> fetch origin
git -C <repo> worktree add <root>/wt/<name> -b simfix-<name> origin/main
git -C <root>/wt/<name> submodule update --init
git -C <root>/wt/<name>/sbbtracker/SBBBattleSim fetch origin
git -C <root>/wt/<name>/sbbtracker/SBBBattleSim switch -c simfix-<name> origin/main
```

`<repo>` is the SBBTracker checkout, `<root>` its parent. Python is the main checkout's `venv/Scripts/python`
(worktrees have none); build the engine after each change
(`tools/build_engine.py <wt>/sbbtracker/SBBBattleSim`) and run with
`PYTHONPATH="<wt>/sbbtracker/SBBBattleSim/rust/python/python;<wt>/sbbtracker/SBBBattleSim;<wt>"`.

### 4. Scouts (cheap model, all groups in parallel)

Spawn one agent per group with `model: haiku` and `effort: medium`. Prompt: the brief path (`docs/simfix/scout.md`, absolute), the log
path, the fight indices and what fight_replay said diverged, the main checkout, and where to write the packet
(scratchpad `simfix/PACKET-<name>.md`). Scouts change no code.

Regroup from their summaries (don't read the packets): packets that blame the same code or concept go to one fixer.
Check a "second cause" or an exception in one packet against the other packets first. On 2026-12-21 a scout's
"phantom" hand card was another group's bug, carried over from an earlier fight against the same opponent.

Scouts can stop at the wrong level (one blamed Celestial Tiger's doubling when the opponent was a knocked-out ghost
with no hero). That's fine: the fixer spot-checks the packet.

### 5. Fixers (strongest model, one per packet, in parallel)

Spawn one agent per packet with the strongest model (Opus). Prompt: the brief path (`docs/simfix/fixer.md`,
absolute), the packet path, the log, the player's in-game name (the local player; `Me` in corpus logs), the worktree
pair, a scratch folder, and the validate command:

```
TRACKER=<wt> bash <wt>/tools/simfix/validate.sh <wt>/sbbtracker/SBBBattleSim <log>
```

The fixer commits on both branches (docs included), doesn't push, and reports in the brief's format.

### 6. Check each fixer's work

Don't just relay the report. Read the code diff (`git show HEAD -- sbbtracker`, `-- rust`), not the tests
and docs in full. Check:

- **Level and shape**: no card id checks in shared code, no new flag that exists only to tell one card apart, no
  test named after a fight or asserting internals. The guide's warning signs list is the
  checklist.
- **Hidden state** (an opponent's hand, an "everywhere" bonus from cards never seen): not guessed from the starting
  board, and no "suspects" list of cards seen on earlier boards. The simulator takes it as an input with a safe
  default; the tracker learns it from what the fight showed (`with_what_the_fight_showed`, `RevealedHands`).
- **Docs**: the rule is in `combat-trigger-order.md` (new or corrected TO-id), and anything disproved is corrected.
- **Validation**: run validate.sh yourself, once, on the combined branch (step 7). No corpus regression; every simcheck change explained by the mechanic.

Send it back to the same fixer (SendMessage) for a real gap rather than patching it yourself.

### 7. Corpus, PRs, report

- With several fixers, combine their branches into one pair (`simfix-<date>`) and open one PR pair: fixes often need
  each other for a fight to come out clean, and every group edits the same docs and corpus baseline.
- Add the real fights to the corpus in the tracker worktree: `tools/make_fixture_log.py <log>
  tests/fixtures/logs/corpus/<name>.log.gz --games 99`, read the result (nothing may identify anyone), then
  `tools/replay_corpus.py --update`, and commit. Never commit a raw log.
- Push both branches and open paired PRs: the SBBBattleSim fork PR first, then the SBBTracker PR that bumps the
  submodule to it and carries tests, docs and corpus. Merging and
  releasing are the user's call unless they've said otherwise.
- Tell the user, per bug, in one or two plain sentences: what was wrong (a missing card, a misunderstood
  interaction, the tracker sending the wrong count, ...) and how it was fixed. Then the replay score before → after
  (e.g. "17/17 fights clean, corpus 126/127"), and anything left as a hypothesis. Name heroes and cards by their
  in-game names, not ids.
- After merge: delete the branches (both repos, local and remote) and remove the worktrees.

## Fixing one divergence yourself

Same worktree pair (step 3), then the guide's checklist with fixer.md's method, which adds two things the guide
says briefly: diagnose by elimination over the *whole card pool* (we only see opponents' boards when we fight them,
so the cause may be a card that's gone), and probe cheaply by replaying the fight with one input changed (a count, a
stat, a steered choice) to see which value comes out clean. Finish with validate.sh, docs, corpus and the
one-sentence explanation as above.

## When a fix proves the docs wrong

Real combat beats the docs. If a fight disproves a TO rule, the guide or a brief, correct the document in the same
change, with the evidence. If the pipeline itself misbehaves (a brief misleads agents, a step is wasted), improve
`docs/simfix/*.md` or this skill too.
