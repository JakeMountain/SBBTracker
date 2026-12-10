# Spec: fight replay and fight sharing

Status: approved 2026-12-08, with all four recommendations below. The engine (per-step detail, per-game fight
logs, report text, anonymized fight export) is on main (#35). The window is next, then `.sbbfight` files, then
links and the web viewer.

## Goal

1. **Watch any fight again, step by step**, the way Hearthstone Deck Tracker replays a game: every attack, summon,
   buff and death, on boards that look like the game's.
2. **Compare the game with the simulator** at every step, see the exact moment they part ways, and send a precise
   report of it in two clicks.
3. **Share a fight** with other players, who can watch it without the simulator internals.

Who it's for:
- *Players* want to see what happened and share a fight.
- *Whoever works on the simulator* wants to find and report its mistakes.

The same window serves both. The comparison parts stay out of the way until they're needed.

## Decisions (all approved as recommended)

| # | Question | Decision |
|---|---|---|
| D1 | How do other players see a shared fight? | Phase 1: a **file** (`.sbbfight`), opened in the tracker. Phase 2: a **link** to a web page that plays it in any browser, with no tracker needed. Links are what people actually paste in Discord, so phase 2 is the real feature; phase 1 makes the format first and gives testers something to use. |
| D2 | Can the web viewer show card art? | It needs the art hosted on the sharing site (the same images as the `card-art-1` build asset, about 28 MB). That makes the game's art more visible than inside our installer. Recommend yes, on the existing Cloudflare site, removable if asked. |
| D3 | Whose name appears on a shared fight? | Nobody's by default: "Player" and "Opponent", with heroes shown. An opt-in "show my name" box per share. Opponents' names are never shared. |
| D4 | How long do links last? | Until the sharer deletes them (from the tracker) or the maintainer does. No expiry. |

## Where it opens

- **Match History:** a **Replay** button in each row, and a "Replay fights" entry in the row's right-click menu.
- **Board Comps tab:** a small "▶ Replay" link on each round's board, which opens that fight.
- **File menu / Settings › Data:** "Open a log file…" (any `Player.log` or `.log.gz`) and "Open a shared fight…" (a
  `.sbbfight` file, or a pasted link in phase 2). Dropping a file on the window opens it.
- `.sbbfight` files are associated with the tracker by the installer, so double-clicking one opens it.

It is a separate window, so it can sit on a second monitor next to the game. It can be resized, and it remembers its
size and position.

## The window

```
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│  Ranked · 8 Dec 21:14 · Mask → Grandmother · 3rd              [Open…]  [Report]  [Share ▾] │ ← title bar
├───────────────┬───────────────────────────────────────────────────────────────────────────┤
│ FIGHTS        │  Round 7 vs Merlin · Lost, 6 damage           View: (Real) (Side by side)  │
│ ▸ 1  Won    ● │ ┌─────────────── IN THE GAME ──────────────┐┌────────── SIMULATOR ──────────┐│
│ ▸ 2  Draw   ● │ │  Merlin  ♥23   [T][T][T] [S]            ││  Merlin  ♥23   [T][T][T] [S]  ││
│ ▸ 3  Won    ● │ │     [5/9][2/8][7/7][4/4]                ││     [5/9][2/8][7/7][4/4]      ││
│ ▸ 4  Lost   ◆ │ │        [3/3][6/2][1/1]                  ││        [3/3][6/2][1/1]        ││
│ ▸ 5  Won    ● │ │              ⟍ attacks                   ││                               ││
│ ▸ 6  Lost   ● │ │        [2/2][9/9][5/3]≠                 ││        [2/2][9/9][2/3]≠       ││
│ ▸ 7  Lost   ◆ │ │     [4/6][1/1][8/8][3/3]                ││     [4/6][1/1][8/8][3/3]      ││
│ ...           │ │  Mask  ♥31   [T][T]                      ││  Mask  ♥31   [T][T]           ││
│               │ └──────────────────────────────────────────┘└───────────────────────────────┘│
│               │ ⚠ Step 4: the game gave Statue +3 attack; the simulator didn't.  [Why? ▾]   │ ← banner
│               │  ●──●──●──◆──○──○──○──○──○──○──○──●   (timeline, one mark per step)        │
│               │  [⏮] [◀] [ ▶ Play ] [▶] [⏭]   Step 4 of 12 · Lancelot attacks Tiny   1× ▾  │
│               ├───────────────────────────────────────────────────────────────────────────┤
│               │ WHAT HAPPENED                                       [ ] Show raw log lines │
│               │  In the game                       │  Simulator                             │
│               │  Lancelot (5/9) attacks Tiny (2/8) │  Lancelot (5/9) attacks Tiny (2/8)     │
│               │  Tiny → 2/3                        │  Tiny → 2/3                            │
│               │  Statue +3 attack (from: ?)        │  —                                     │
└───────────────┴───────────────────────────────────────────────────────────────────────────┘
```

### Title bar
- The game: mode, date and time, starting → ending hero, and your placement.
- **Open…** opens a log file or a shared fight.
- **Report** opens the report dialog (see Reporting a simulator problem).
- **Share ▾** offers "Share this fight…" and "Save as file…".

### Fight list (left)
- One row per fight: round, result, and opponent hero portrait.
- A status mark on the right:
  - ● (grey): the simulator matched the game.
  - ◆ (red): the simulator parted ways. Hover shows "at step N: …".
  - ○ (hollow): couldn't be compared; hover gives the reason.
- Selecting a row loads that fight at step 0. The list can be hidden to give the boards more room.

### Boards
- **Layout:** each panel draws the fight like the game does, with the opponent on top and you below.
  - Characters: front row of 4 (slots 1–4) and back row of 3 (slots 5–7).
  - Next to each board: hero portrait with health, the treasures, and the spell if one was cast.
- **Card tiles** use the tracker's card art:
  - attack bottom-left, health bottom-right;
  - a golden frame for golden copies.
- **This step's changes** are drawn on the tiles:
  - The attacker is lifted slightly and an arrow is drawn to the defender.
  - A stat change shows a small badge for one step: green `+3/+0`, red `-0/-5`.
  - A dead character fades to grey with a ✕, and its slot stays empty from the next step.
  - A summoned character appears with a soft glow and a "new" tag for that step.
- **Real vs simulator:** a red outline and a small ≠ marks every character whose attack, health or presence differs
  between the two panels at this step. Hovering a tile shows the card's name and text, its stats in the game and in
  the simulator, and the step's events that touched it.
- **View modes:**
  - **Real** shows one wide panel: the game only. This is the default for fights that matched, and for shared fights.
  - **Side by side** is the default for fights that parted ways.

  The choice is remembered.

### The divergence banner
Shown from the first step where the panels differ, in plain words built from `Divergence`:
- what differs: attack target, a summon, a death, stats, or the result;
- the two values;
- the cards involved.

"Why? ▾" expands the possible culprits, i.e. cards the log shows acting on those characters in that step. Clicking
the banner jumps to its step.

After that step the simulator plays its own fight, so its panel keeps drifting. A muted note says so. Later
differences are still outlined, but they aren't new findings.

### Timeline and controls
- **Steps and beats** (added 2026-12-10): a step is an attack and everything up to the next one; each step is cut
  finer into **beats**: the attack itself (its hits and the deaths they cause), then each effect after it that
  changed the board (a Last Breath, a slay, a buff, a spell...), in order. Step 0's first beat is the starting
  boards. The game's beats start at its effect lines (`PlayFX`, `CastSpell`); the simulator's at each ability it
  fires (the fight observer's `trigger` / `trigger_end`). An effect that changed nothing (a quest counter, gold)
  joins the beat before. Fights are still *compared* by step: within a step the simulator may do the effects in
  another order.
- **Matching the two sides' beats:** side by side, a step's beats are matched by the card that acted (a diff of the
  two lists); a beat only one side has stands alone, and the other panel shows its board as it was ("nothing here").
  That is what shows *where* in a step the simulator goes wrong: the game does Water Wraith's buff first, the
  simulator last; the Shoulder Faeries' buff gives 35/14 in the game and 16/14 in the simulator.
- **Timeline:** a row of **big dots**, the fight's start and then each attack; clicking or dragging moves along
  it. The selected step opens a **column of small dots** above its dot, one per effect after the attack, the first
  nearest; clicking one goes to it, and the one shown is labeled with what acted. A closed step with effects has a
  short tick above its dot (longer for more effects). The bar is as tall as the fight's longest column, so it doesn't
  jump while stepping; a column of more than six packs its dots closer.
  - The divergence is a red ◆, on the beat of the differing step where a difference that lasts to the step's end
    first shows (the culprit), and everything after it is hollow ○.
  - Side by side, an amber dot is a beat where the two sides differ only for the moment, or only one side has it:
    the effects' order, which the step's end doesn't keep. Characters that differ only for the moment are outlined
    amber, not red.
  - The last mark (the fight's end) is a square.
- **Buttons:**
  - fight's start, previous attack, previous beat, **Play/Pause**, next beat, next attack, fight's end;
  - "Step N of M · <the attack> · effect k/n: <what acted>";
  - a speed menu: 0.5×, 1× (an attack a second; an effect takes half that), 2×, 4×.
- **Panels:** each panel's title says what its beat is ("IN THE GAME · Last Breath: Wombats in Disguise").
- **Animation:** Play moves the boards on smoothly; stepping by hand is instant. "Reduce motion" in Settings turns
  animation off.
  - **An attack** plays in two halves around the impact: a melee attacker glows and lunges along a curved, tapering
    gold arrow; a ranged one ("Ranged!" in the log) recoils and its shot flies along a dashed arc. On impact a star
    and a ring burst where it lands, the characters hit shake, and each one's damage pops up on its corner as a red
    splat ("-16"). Deaths and stat badges come in after the impact; a badge that only repeats the damage isn't drawn.
  - At rest the attacker stays a little forward, with its arrow, star and splats, so a still frame reads the same.
  - An attack's animation takes up to 650 ms and an effect's 320 ms, shortened to fit faster speeds.
- **Keys:**
  - ← / →: a beat;
  - Ctrl+← / Ctrl+→: an attack;
  - Space: play/pause;
  - Home / End: the fight's start/end;
  - D: jump to the divergence;
  - ↑ / ↓: previous/next fight;
  - Ctrl+C: copy report (it lists the step beat by beat, both sides).

### What happened (bottom)
- Each side's events for this step in plain sentences, e.g. "Lancelot (5/9) attacks Tiny (2/8)", "Tiny → 2/3", "Statue
  +3 attack (from: Medusa?)". The simulator's buffs have no event of their own, so its beats end with the same
  "Name → a/h" lines the game's log has.
- The beat shown stands out and the rest of the step is faded, scrolled to the beat.
- Lines that differ between the two sides are tinted.
- "Show raw log lines" swaps the left column for the exact log lines of the step, with line numbers, for debugging.
- The divider can be dragged, and the panel can be collapsed.

### Empty and error states
- **No log for this game** (played before 4.22, and the game has since overwritten its logs): "This game's fight
  log is no longer available. Fights are kept from 4.22 on." Offers **Open a log file…**.
- **A fight that can't be compared** (a board cut short, an unsupported card): the game side still replays, and the
  simulator panel shows the reason.
- **Loading:** a spinner in the boards area. Replaying runs off the UI thread, so the window never freezes.

## Reporting a simulator problem

**Report** opens a dialog:
- **What looks wrong?** A note box, e.g. "Statue should get +2, not +3".
- **Preview:** the report text that will be copied, shown in full and read-only. It holds:
  - the tracker and simulator versions;
  - the fight's round;
  - both starting boards (cards, stats, golden, slots, hero, treasures, spells);
  - the current step, with both sides' events and boards;
  - the divergence and the note.

  It contains no player names or account ids.
- **Buttons:**
  - **Copy** (to paste to a developer or into an issue);
  - **Save fight for a test** (the fight's log lines, anonymized, as `.log.gz`);
  - phase 2: **Send to the developer**, which uploads the anonymized fight with the note over the log-sharing
    channel, if the user has sharing turned on.

## Sharing a fight

### What's in a shared fight (`.sbbfight`, format version 1)
It is gzipped JSON, at most 256 KB, and holds:
- the format version, tracker version, simulator commit and game build;
- the fight: round, game mode, heroes, result and damage;
- the **anonymized log lines of that fight** (`anonymize.Anonymizer`, checked with the fixture's leak test), so any
  tracker can replay it again with its own simulator;
- the **steps already worked out**:
  - the game's, plus the simulator's as of sharing, with board states and event sentences;
  - this lets the web viewer play it without running Python.
- the sharer's optional title, note, and opted-in display name.

No player names apart from that opt-in, no account ids, no server address, no session ticket.

### Share dialog
- **Preview:** a still of the fight's first step.
- **Title**, defaulting to e.g. "Round 7: Mask vs Merlin".
- **Note:** optional.
- [ ] **Show my name** (off by default).
- A line saying exactly what is shared, with a link to the privacy page.
- **Buttons:**
  - **Save as file…** (phase 1);
  - **Create link** (phase 2): uploads the fight, copies the link, and shows it with "Open in browser".
- The tracker keeps a local list of the links you made (`shared-fights.json`, holding each link and its delete
  token), under Settings › Data › "My shared fights", with a Delete button for each.

### Opening a shared fight in the tracker
- **What opens:** a `.sbbfight` file, a double-click on one, a drop onto the window, or (phase 2) a pasted link.
- **How it looks:** the window in Real view, with the fight list holding just that fight. The title bar shows the
  sharer's title and note.
- **Re-run with my simulator** replays it against the local simulator. This is how a fixed simulator is checked
  against a fight someone reported.

### Phase 2: links and the web viewer
- **Server** (the existing `server/log-upload` Cloudflare project):
  - `POST /api/v1/fights` takes the `.sbbfight` JSON and returns an id and a delete token. It is rate-limited per
    hashed IP like log uploads, with the 256 KB cap.
  - `GET /api/v1/fights/<id>` returns the fight.
  - `DELETE /api/v1/fights/<id>` takes the token.
  - Fights are stored in a D1 table, `fights`, with an id, the JSON, a hash of the delete token, created_at and a
    hashed IP.
  - Ids are 10 random base62 characters: unlisted and unguessable. There is no public index.
- **Page** `/f/<id>`:
  - the same board drawing, timeline, controls and "What happened" list as the window, in plain HTML and JS, reading
    the precomputed steps;
  - Real view by default, with a "Show simulator" toggle when the share included it;
  - card art served from the same site (D2);
  - a "Download .sbbfight" link;
  - a small "Report this fight" link, which emails the maintainer.

  It must work on a phone, because Discord links get opened there.
- **Privacy page:** a section on shared fights: what's in them, that the link is unlisted but anyone with it can
  watch, and how to delete one.

## Behind the window (for whoever builds it)

- **Engine** (no Qt, testable), on the `fight-replay-viewer` branch:
  - `fight_replay` gives, per fight, both step lists with full board states, event sentences, per-step
    differences, and the `Divergence`;
  - the report text builder;
  - the anonymized single-fight export.
- **Model:** `FightReplayModel(QObject)` holds the loaded game, the selected fight, the current step and the view
  mode, and emits a signal when any of them change. The widgets only draw from it, as the overlays do with
  `OverlayState`. Loading and replaying run on a `QThread`, with a cancel when the selection changes.
- **Board widget:** one `ReplayBoard` widget per panel, painting from a step's board state. It shares the art and
  frame drawing with `windows/board_comps.py` and doesn't copy it. Animation uses `QPropertyAnimation` on a
  0→1 progress value, and the paint code blends from the previous state.
- **Per-game fight log:** at game end, `matches/<game id>.log.gz` holds the game's filtered log lines. It is
  deleted with the match, included in the match backups, and never uploaded.
- **Strings** use `tr()`, and colours come from the tracker's theme constants. The red for differences must still be
  readable for colour-blind users, so it also gets the ≠ mark.

## Tests

- **Model:** stepping, jumping to the divergence, the view-mode defaults, and moving to the next or previous fight.
- **Board widget:** paints offscreen at step 0, at the divergence and at the result. There is a pixel snapshot of
  one fixture fight to catch layout regressions.
- **Report text:** has the expected sections, and no names or ids from the fixture.
- **`.sbbfight`:**
  - writing then reading a file returns the same fight;
  - the size cap holds;
  - the fixture's leak checks pass;
  - opening a fight shared by an older tracker works, or says why it doesn't.
- **Phase 2 server:**
  - upload, fetch and delete, with the token checked;
  - the rate limit and size cap hold;
  - a fetch with an unknown id gets a 404.
- **Web viewer:** the page plays the fixture fight (a headless browser check in CI).

## Order of work

1. The engine pieces (in progress) and the per-game fight log.
2. The window: model, board widget, timeline and controls, the "What happened" list, the report dialog. **Ship this
   on its own first.**
3. The `.sbbfight` file: save, open, and the file association.
4. Phase 2: server endpoints, the web viewer, links in the share dialog, "My shared fights", and the privacy page.

## Later

- Replaying a whole game (shop phases too), like HDT. The log has the shop actions, so this is possible.
- Sharing straight to Discord, with an embed image of the fight's first step (the web page's Open Graph image).
- A community "simulator problems" queue fed by **Send to the developer** reports, with a shared fight per report.
