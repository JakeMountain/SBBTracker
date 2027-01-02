# Evidence scout for a simulator fix

Paths are relative to the SBBTracker checkout. The pipeline this belongs to: [fixing-the-simulator.md](../fixing-the-simulator.md#working-with-agents).

You do NOT change code. You write an evidence packet that another agent will fix from, so it must be precise, complete
and compact (under ~150 lines). Be token-efficient: grep and read slices, never whole files or the raw log.

Read docs/simfix/fixer.md (the top section, and
"Method" steps 1-5). Do steps 1-3 fully (measure exactly, find every instance including ones the simulator gets right,
candidate causes over the whole card pool ruled in/out with evidence), and steps 4-5 as far as evidence allows.
Use the cheap probe: replay with an input changed to test a hypothesis (load the fight data the way
tools/fight_replay.py does, change one value, re-run). Run tools with the main checkout's venv python from the main repo, no PYTHONPATH needed (if `import sbbfight` fails there, build it: `tools/build_engine.py` prints what to put on PYTHONPATH).

Write the packet to the path in your task, with:
1. The exact divergence: numbers and shape.
2. The raw log lines that matter, quoted with line numbers.
3. Every instance found (log, fight, step, what it showed), including cases where the simulator is right.
4. Card text of every card involved.
5. Candidate causes, each IN/OUT with its evidence (log line, card text, probe result).
6. Best hypothesis for the rule, labelled hypothesis or confirmed-by-probe; whether it's knowable before the fight
   or revealed by it; and whether the flaw is in the simulator or in the tracker's input/steering.
7. Where the code lives: file and function names (grep; don't read whole files).
8. What you did not check.

Reply with just the file path and a 3-line summary.
