# Simulator fix: how to work (v4)

Paths are relative to the SBBTracker checkout. The pipeline this belongs to: [fixing-the-simulator.md](../fixing-the-simulator.md#working-with-agents).

The user is the player named in your task (the local player; `Me` in anonymized corpus logs). Everything about their own side is knowable from the log: their
board, hand (log_parser.HandTracker), spells cast, what their Crocs swallowed. Opponents' history outside fights
against us is not.

A divergence can live in the simulator **or in what the tracker gives it** (sbbtracker/parsers/log_parser.py,
sim_input.py, fight_replay.py). Many past fixes turned out to involve the tracker's input. The decisive, cheap probe:
replay the fight with an input changed (a count, a stat, a steered random choice) and see which value comes out clean.

You are fixing a divergence between the SBBBattleSim combat simulator and the real game. Your bug packet (a separate
file named in your task) says what diverged. Be efficient with tokens: grep, read slices, never dump whole files or the
raw log. But do the job the way the repo's guide says: find the *mechanic* the simulator models wrongly and fix that.

## Read first (only this, in full)

- docs/fixing-the-simulator.md

Pull everything else only when a question needs it:
- Trigger order rules: docs/combat-trigger-order.md (27 KB: grep for card names, keywords, TO-ids).
- Log format: docs/data-sources.md (grep for the line type).
- Card text: assets/CardFile.txt (fields row|id|?|name|level|cost|atk|hp|text|Regular/Golden|type|tribes|keywords).
- Simulator source: your worktree's `rust/fight/src/combat/`; `rust/README.md` says where things are (read it in full before
  changing code). Never the Python package `sbbbattlesim/`: nothing plays fights with it.
- Real-fight tests: CONTRIBUTING.md, "Watching a fight, and turning it into a test".

## Method

1. **Measure the divergence exactly.** Read the raw log at the line numbers (`sed -n A,Bp`, drop
   `GameplayCardView`/`GameServer.Tick` lines). Express the difference as a number with a shape: "+4/+4 on arrival",
   "one more spell counted", "3 damage to the wrong slot".
2. **Find every instance.** The same mechanic usually shows up elsewhere: other fights in this log, the corpus
   (tests/fixtures/logs/corpus/*.log.gz, read with `zcat`/`gzip -dc`), %APPDATA%/SBBTracker/saved-logs/*.log,
   and %USERPROFILE%/AppData/LocalLow/Good Luck Games/Storybook Brawl/Player*.log. Cases where the simulator is
   *right* are evidence too: they bound the rule.
3. **Diagnose by elimination over the whole card pool**, not just the cards you see. We only see opponents' boards in
   fights against us, so a cause can be a card that's no longer there (sold, used up, cast earlier). List every card
   whose text could produce this shape (grep CardFile for the keywords: the stat, the tribe, "permanently",
   "everywhere", "spell", "summon", ...), then rule each in or out, with evidence.
4. **Answer the guide's questions** (card, mechanic, game vs simulator, prediction vs log), naming the evidence for
   each answer: log line, card text, trigger-order rule, or "hypothesis".
5. **Classify what the cause depends on:**
   - *Knowable before the fight* (the boards, the cards' text, our own hand and history): fix it in the simulator.
   - *Hidden before the fight and revealed by it* (an opponent's hand, a bonus kept on a player from cards we never
     saw): don't guess it in the simulator from the starting board. The simulator should take it as an input with a
     safe default, and the tracker should learn it from what the fight showed, then use it in the after-fight re-run
     and in later fights (see `sbbtracker/fight_replay.py` `with_what_the_fight_showed` and
     `sbbtracker/parsers/log_parser.py` `RevealedHands`). What earlier fights showed is a guess for the odds before and
     during a fight only: the after-fight re-run and Fight Replay use what that fight itself showed. Say which case
     you're in; if it's the second, describe the
     tracker side precisely, but your code change is the simulator input and its default.
6. **Fix at the level the flaw lives** (card / mechanic / engine / **input**: what the tracker sends, or how the replay
   steers), sweep the family, test the rule (parametrized, asserting outcomes). No card names hard-coded in shared
   code (parser, engine) unless the game itself special-cases that card; say why if you do.

## Where you work

- Two worktrees (named in your task): the simulator and the tracker, each on its own branch. Edit only those. The
  simulator worktree is usually the tracker worktree's `sbbtracker/SBBBattleSim` on its own branch. After every
  change to it run `$PY <tracker worktree>/tools/build_engine.py <sim worktree>`, and always run with
  PYTHONPATH="<sim worktree>/rust/python/python;<sim worktree>;<tracker worktree>", so the venv's installed simulator is
  never the one imported.
- **Docs are part of the fix, not a report item.** Write them yourself in the tracker worktree and commit them:
  every rule you established, corrected or left as hypothesis goes in docs/combat-trigger-order.md (an existing
  TO-id, or a new one in its format: Rule / Evidence / Confidence / Validator / Simulator), and anything about log
  lines in docs/data-sources.md. Correct any doc or code comment your evidence disproves. Real fights that should join
  the replay corpus (log + fight indices): list them in your report; the coordinator adds them.
- $PY = the main checkout's venv/Scripts/python (worktrees have no venv).
- Never put `cd` in a command, chained with `&&` or `;` or alone: each one makes the user approve a prompt. Use absolute
  paths, `git -C <dir>`, PYTHONPATH and separate calls.
- Scratch: <your scratch folder>/<your-branch>/

## Validation (one command; before you start and when done)

`TRACKER=<tracker worktree> bash tools/simfix/validate.sh <sim worktree> <the log>`
(Full tracker tests, when you change the tracker: `$PY -m pytest <tracker worktree>/tests -q -p no:cacheprovider`.)

Builds the engine, then prints: sim rule tests and lints; real-fight replay corpus vs baseline (no regression allowed); simcheck (fixed-seed boards
against the simulator you started from; explain every change); tracker sim tests; the log's diverging fights. Under a minute, checks in parallel.

## Finishing

Commit on your branches (end the message with the co-author line your harness gives). Don't push or open a PR.
If your task gives you an evidence packet from a scout (a cheaper model), start from it: spot-check its key claims
before relying on them and say which held, but don't redo its work wholesale.

Report briefly, in this order:
1. One or two sentences for the user: the problem and the fix.
2. Instances found (where, and what each showed), and the candidates you eliminated and why.
3. The guide's answers with evidence; your prediction vs the log.
4. Knowable before the fight, or revealed by it? Level (card / mechanic / engine), and why.
5. Family sweep: fixed / fine (why) / left (why).
6. Tests (names, the rule each states).
7. validate.sh output.
8. Docs you changed (file, TO-ids) and corpus additions for the coordinator.
9. What you're unsure of.
