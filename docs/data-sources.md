# Where the tracker's data comes from

Everything SBBTracker knows comes from one of four places:

1. **The game's text log** (`Player.log`). This is the main source.
2. **The screen and Windows itself**: where the game's window is, whether it's in front, where the mouse is, and
   a screenshot of the hero portraits.
3. **Data and art we ship**: the card database, card art, UI art and the battle simulator's card rules.
4. **What the tracker saved earlier**: match history, settings and the position it had read the log up to.

The game has no API, and the tracker doesn't read its memory or network traffic.

This page records what each source does and doesn't give us. It was checked against logs from client
**0.74.16** (`BuildId:0.74.16|Atlantis`, `CardDatabaseVersion:cardFile_1667806682820_set1only`) in December 2026.
The game's server can change any of this without warning.

| Source | Gives | Read by | Reliability |
|---|---|---|---|
| `Player.log` | Game start, lobby, every player's health, gold, XP and place, your shop and hand, both boards at every fight, the fight play by play, results | `parsers/log_parser.py` | Good. Only covers the current and previous game launch |
| `record_*.txt` | A binary record of each game, kept indefinitely | `parsers/record_parser.py`, `record_import.py`; `parsers/record_actions.py` (card actions, not used by the tracker yet) | Results and card actions decoded for 0.74.16 (transport 0.16.9). No queue name, so some modes are guessed |
| Window and DPI (Win32) | The game window's client rect, monitor DPI, whether it's in front | `utils/sbb_window_utils.py` | Good. Polled every 0.5 s |
| Screen capture | The order of the hero portraits at the top of the screen | `utils/portrait_order.py` | Good when the heroes have art. It's the only source for tie order |
| Mouse position | Which portrait is hovered | `windows/overlays.py` (`MouseDetectionPoller`) | Good. Polled every 100 ms while hovers are on |
| `assets/CardFile.txt` | Card names, ids, tier, base stats, tribes, keywords, card text (regular and golden), whether a card is in the pool | `utils/asset_utils.py` | Frozen at the original tracker's last update (Dec 2022) |
| `docs/reference/hatball/` | Card rulings and rules sections from Hatball Fork, a community reference (not read by the tracker). Refresh with `tools/fetch_hatball.py`; look up a card with `tools/card.py` | Nothing in the app; `tools/card.py` | Community site, not the game. For people and agents working out how cards interact; see its README |
| `cards/*.png` | Card art | `asset_utils.get_card_path` | Not in git; copied from an install |
| `sbbfight` (the simulator, in Rust) | How each card behaves in a fight | the simulator | Hand-written. Cards it doesn't play fight as plain stats |

---

## 1. The game log: `Player.log`

**Where:** `%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl\Player.log`. On Linux under Proton it is
under `~/.steam/steam/steamapps/compatdata/1367020/pfx/drive_c/users/steamuser/AppData/LocalLow/...`
(`paths.sbb_root`).

**Lifetime:** Unity's standard player log. Each time the game launches, the old log is moved to
`Player-prev.log` and a new `Player.log` starts. So at most two launches of history are ever on disk. One launch
can hold many games: a 25 MB log held 5 ranked games. A finished game the tracker never read (because it wasn't
running) is lost after two more launches.

**How it's read:** `log_parser.run` follows the file like `tail -f`, using pygtail. The byte offset it has read
up to is kept in `%APPDATA%\SBBTracker\logfile.offset`. When the tracker starts in the middle of a game, it
re-reads that game from its start: the `REQUEST MATCHMAKER` line if there is one after the previous game ended,
otherwise its `ActionConnectionInfo` line (`current_game_start`). Deleting the offset file ("Reattach") re-reads the whole
log. Finished games are deduplicated by game id.

### Line format

Most of the log is Unity and UI noise: `touchPos:`, `TARGETING:`, `[GameplayCardView.Grab]`,
`[GameServer.Tick]`, memory reports. That is about 95% of the lines: one 5-game log had 15,672 event lines out of
302,590. The game's own events are the lines that
start with `[RECV] @0 [ActionName] …`. They are the messages the client got from the server. Every line seen so
far has `@0`.

A **player reference** is the first 10 characters of the player's name, then `<U>` (you) or `<x>` (anyone else).
A name shorter than 10 characters is padded with spaces, so references like `The Field <x>` happen. This 13-character
token is the only player key in most events, and the tracker uses the 10-character part as the player id
everywhere (`playerid`).

Two players whose names share the first 10 characters would collide. That hasn't been seen yet, but since 4.22 the
tracker tells them apart (`log_parser.PlayerIds`, per game):
- `ActionAddPlayer`, `ActionEnterBrawlPhase` (both fighters) and `ActionEnterResultsPhase` carry the account id, so
  each account gets its own player id. The first account keeps the bare reference, so ids only change on a
  collision. The next one gets `reference#2`, and a warning is logged.
- Cards (`ActionCreateCard`, `ActionUpdateCard`) and `ActionBrawlComplete` carry only the reference and the `<U>`
  mark. That is enough: every fight in the log is between you and one opponent, so `<U>` is you and `<x>` is the
  opponent named by the fight's `ActionEnterBrawlPhase`.
- The lines that carry only a bare reference outside your fights can't be told apart: `ActionModifyXP`,
  `ActionModifyNextLevelXP`, `ActionModifyGold` and the next opponent named by `ActionEnterShopPhase`. The tracker
  doesn't read who they name.

A full player block, as in `ActionAddPlayer`, `ActionEnterShopPhase`, `ActionEnterBrawlPhase` and
`ActionEnterResultsPhase`:

```
Mountain23<U>=='Mountain2360'==D24E…2B82 Health:40 Gold:2 XP:0 NextLevelXP:3 Level:2 Place:2 Wins:0 Treasures:0 TeamAlign:None TheFates<2bd163ae>
└ reference ┘   └ full name ┘  └ 32-hex account id ┘                                                                   └ hero<card uid> ┘
```

The 32-hex value is a stable id for the player's account (`glg_id` in the code). Bots have ids of the form `bot-N`.
A game where every opponent is a bot is a practice game. Ranked lobbies can have a bot or two as well.

A **card reference** is `Name<uid>`. Name is the card's English name with spaces removed (`Hermes'Sandals`,
`Skip,theTimeSkipper`), and the uid is 8 hex characters, unique within the game. A card keeps its uid while it
moves between zones, but the fight copies of characters get new uids each fight (a treasure keeps its own). The name is the **only link** between the log and
the card database, art and simulator (see section 3).

A **card line** (`ActionCreateCard` / `ActionUpdateCard`):

```
BabyDragon<692d5cde> Mountain23<U>:Shop[2] 3/2 Cost:2 Flags:+M
DarkwoodCreeper<14abdf7d> Goatado429<x>:Char[5] 22/21 Subtypes:Treant,Good Cost:3 Flags:+G
BravePrincess<779bfea4> BlackSoap5<x>:Char[0] 20/0(-10) Subtypes:Good,Royal,Monster
```

- **Zone and slot:** `Shop`, `Hand`, `Char` (board slots 0-6: 0-3 front, 4-6 back), `Treasure` (0-2), `Spell`, `Hero`,
  and `NONE`.
- **Stats:** attack/health. During a fight, health can carry the damage taken, as in `20/0(-10)`: the health
  shown is what's left, and the bracket the damage taken so far. Until a game fix announced 2026-12-30, Shrivel's -12
  Health was counted there too (`0/19(-12)`, with no `ActionDealDamage`). The log parser can't read the bracket, but it
  only happens in mid-fight updates, which the tracker ignores. The fight replay reads it (see below).
- **`Cost:`** is the card's cost.
- **`Subtypes:`** (tribes) appear **only when they differ from the card's printed tribes**, for example a unit made
  a Monster. Otherwise the tracker takes the tribes from `CardFile.txt`. They are what the board makes of the card:
  under Beauty every character shows Good and Evil (`Subtypes:Good,Dwarf,Evil`, a Statue `Subtypes:Good,Evil`). A
  character created mid-fight gets them in the `ActionUpdateCard` that follows its `ActionCreateCard`.
- **`Counter:`** is the quest counter: what is left to do. A quest character without one has no quest (a golden made
  by tripling); a golden from the shop has one.
- **`Flags:`** is a set of letters and digits. `G` is golden. Also seen: `M`, `L`, `T`, and digits `2`/`3`.
  Their meanings aren't confirmed. They show up on shop and hand cards (`M` is on nearly every shop card), and the
  tracker ignores them.

### Events, and what the tracker does with them

Counts are from one 5-game, 25 MB log.

| Event | Count | What it carries | Used for |
|---|---|---|---|
| `REQUEST MATCHMAKER FOR 8P_RANKED_Atlantis` (not a RECV line) | 1/game | The queue: `8P_RANKED_…` or `100P…` (SBB99). There is none for group lobbies | Game mode. SBB99 when the queue holds `100P`, otherwise Ranked; Practice when every opponent is `bot-N` (the revived server fills ranked lobbies with a bot or two, so one bot isn't enough; up to 4.21 it was, and those ranked games were saved as Practice); Group when there is no matchmaker line. The queue itself is saved with the match (`queue`) |
| `ActionConnectionInfo` | 1/game | `SessionId`, `BuildId` (client version and server name), `ServerIP`, `CardDatabaseVersion` | Game start. Match id = SessionId plus `-N` for later games in the same launch (`GameIds`), because the revived server **reuses one SessionId for every game in a launch** |
| `ActionEnterIntroPhase` | 1/game | nothing | — |
| `ActionPresentHeroDiscover` | 1/game | The hero choices: `TheFates<uid>`, `Evella<uid>`, … | Hero pick stats on the hero selection screen |
| `ActionAddPlayer` | about 8 per round | The full player block for every player: health, gold, XP, level, place, wins, treasure count, alignment, current hero | Health and XP graphs, leaderboard place (portrait order), names, heroes, gold (tie-break) |
| `ActionEnterShopPhase` | 1/round | Your player block, your next opponent, `Round:N` | Round number |
| `ActionEnterBrawlPhase` | 1/round | Both fighters' full blocks | Start of a fight: the next `CreateCard` lines are the two boards. Each fighter's `Level:` here is the hero level the simulator uses. Their account ids tell apart players whose references collide |
| `ActionCreateCard` | many | A card appearing. At fight start, every card of both boards (characters, treasures, the spell cast that turn, the opponent's hero) | **Fight boards** for the board view and the simulator. In the shop phase, your shop and hand |
| `ActionUpdateCard` | many | A card's new stats, zone or slot | Your shop (debug window); your hand (Time Flies); fight replay |
| `ActionMoveCard` | | `Name<uid> --> Zone[slot]` | Your hand |
| `ActionRemoveCard` | | `Name<uid>` | Your hand |
| `ActionAttack` | per attack | `Attacker<uid> --> Melee!0 --> Defender<uid>` (`Ranged!0` for ranged) | Fight replay only |
| `ActionDealDamage` | per hit | `Source<uid> --> N --> Target<uid>`. Damage from a treasure is credited to its owner's hero | Fight replay only |
| `ActionDeath` | per death | `Name<uid>` | Fight replay only |
| `ActionCastSpell` | | `Spell<uid> --> Target<uid>` or `NONE<00000000>`. Seen in the shop; spells in a fight show as `PlayFX`. One per spell, though Black Prism's cast on all your characters counts as one spell for each (TO-035) | Fight replay; Croc Bait's target (what your Captain Croc holds); your spell count |
| `ActionTransformCard` | | `Name<uid>`. Seen in the shop (triples, Lonely Prince); in a fight a transform is a `RemoveCard` and a `CreateCard` | An upgraded Captain Croc keeps what it holds |
| `ActionBrawlComplete` | 1/fight, the last one included | `Winner<x> --> damage --> Loser<U>`, or `<?> --> Draw:0 --> <?>` | The fight's result (`JOB_FIGHTRESULT`), saved with the fight since 4.21; also revealed-hand bookkeeping |
| `ActionEnterResultsPhase` | 1/game | Your final block plus `Placement:`, `Rank:` (MMR change), `Dust:`, `Crowns:`, `WinOfDay:`, and your **final board** in `{…}` | End of game: placement and MMR |
| `ActionModifyGold` | | `Mountain23<U> $-2` | Marks the end of the post-fight player updates |
| `ActionUpdateTurnTimer` | | `Enabled:True Sec:36 TimeStamp:…` | Re-arms player updates |
| `ActionModifyXP`, `ActionModifyLevel`, `ActionModifyNextLevelXP` | | Per-player XP and level changes | Ignored. The player blocks carry the totals |
| `ActionPresentDiscover` | | Treasure or card choices, shown as `UNKNOWN<uid>` | Ignored. They are hidden in the log |
| `ActionPlayFX` | | `FX_NAME Source<uid> --> Target<uid>[,Target<uid>…]`: an effect's animation, from the card that did it | Fight replay; `FX_TRIPLECARDS_START` (the three uids merged), `FX_GENERIC_LASTBREATH` and `FX_UNIQUE_CAPTAINCROC_SUMMON` for Captain Croc. Not every Last Breath plays `FX_GENERIC_LASTBREATH`: Wretched Mummy's is `FX_UNIQUE_WRETCHEDMUMMY` (on itself, then the projectile to its target), so finding Last Breaths by FX name misses some |
| `ActionRoll`, `ActionUpdateLocked`, `ActionPlayVO`, `ActionEmote`, `ActionUpdateEmotes`, `ActionShopkeeperText` | | Cosmetic | Not read |

**How a fight board is gathered:** after `ActionEnterBrawlPhase`, every `ActionCreateCard` is added to one of the two
boards. In the 87 fights of the 0.74.16 logs checked, the cards always came as: the opponent's hero, one
`ShopkeeperText`, then the rest. The first event after them was `Attack` (48 fights), `PlayFX` (37) or
`BrawlComplete` (2, both boards empty). Nothing else ever came between the cards.

The opponent's hero card shows their health as its stats (`CelestialTiger<..> Name<x>:Hero[0] 0/8`). An opponent
already knocked out of the game, a ghost, shows 0 or less (`0/-6`), or at exactly 0 no stats at all (the log
leaves out stats of 0/0, as on spells and treasures: `FallenAngel<..> Name<x>:Hero[0]  Cost:0`; `log_parser`
reads that as 0/0). The simulator's input then says
`knocked_out: True`, and the ghost fights without its hero's ability (combat-trigger-order.md TO-037).

Since 4.22 the rule is an allowlist (`log_parser.BOARD_END_EVENTS`):
- The boards end at the first event of the fight (`FIGHT_EVENTS`: `PlayFX`, `Attack`, `DealDamage`, `Death`,
  `CastSpell`, `UpdateCard`, `BrawlComplete` …).
- They also end at any event that belongs between fights (`GAME_EVENTS`: a new round, player updates, the results …),
  for a fight cut off by a disconnect. That event is then handled as usual.
- `ShopkeeperText`, `PlayVO`, `Emote` and `UpdateEmotes` are skipped (`COSMETIC_EVENTS`).
- **An event the parser doesn't know is skipped too**, and logged once as a warning in `sbbtracker.log`, so it can be
  classified. Before 4.22 any unknown event ended the boards, so a new cosmetic event from the server would have cut
  every board short. A test replay of a log with an unknown event inserted after every third card gave the same
  boards and match data as the original log.

A board without a hero is still logged as an error, as a last check.

**When the game changes a line's format**, the tracker counts the lines of a kind it knows but couldn't read
(`LogState.unreadable`, per game). From `UNREADABLE_LIMIT` (5) on, the main window says so above the tabs, and names
the game's build when it isn't `log_parser.TESTED_BUILD`. Update that constant along with the logs in
`tests/fixtures` (a test compares them). An event that is *renamed* isn't counted: to the parser it is an unknown
event, like a new cosmetic one.

`ActionSummonCharacter`, `ActionSlayTrigger` and `ActionDeathTrigger` are named in the parser, but none appeared
in 0.74.16 logs. Summons arrive as `ActionCreateCard` during the fight.

### The fight, play by play

Between a fight's boards and its `ActionBrawlComplete`, the log has every step of the fight. The tracker itself only
uses the boards and the result; `tools/fight_replay.py` (`sbbtracker/fight_replay.py`) reads the rest to replay the
fight through the simulator. What it relies on, checked on 0.74.16 logs:

- **Attacks:** one `ActionAttack` per attack, in order, followed by the two hits (`ActionDealDamage`, the attacker's
  first; a ranged attack has no hit back) and the deaths. A hit for 0 is logged too. An attack out of turn (Court
  Wizard, Lightning Dragon's start-of-brawl attack) has `PlayFX FX_GENERIC_ATTACK_EXTRA Attacker --> Attacker` just
  before it.
- **Before an attack:** effects that happen when an attack is declared come before its `ActionAttack` line: Rotten
  Appletree's hit on the attacker, and Medusa's Statue, which already is the defender in the `ActionAttack` line.
- **Summons and transforms:** a character that appears during a fight is an `ActionCreateCard` with a **new uid**,
  in its player's `Char[slot]`, with its stats. A transform (Medusa, Pigomorph) is an `ActionRemoveCard` of the old
  card and an `ActionCreateCard` in the same slot; `ActionTransformCard` isn't used in fights. A spell cast during the
  fight at random (Monster Book) is an `ActionCreateCard` of the spell. The `CreateCard` stats are the card's own
  without what the player and the board add: a Mirror Mirror copy is `1/1`, then `PlayFX
  FX_UNIQUE_MIRRORMIRROR_SUMMON MirrorMirror --> copy`, then one `ActionUpdateCard` with everything it arrives with
  at once, the player's "everywhere" bonus and the board's supports and auras alike (Medusa `1/1`, then `17/1`: +6
  Chupacabra bonus, +10 Boom Hilda). Nothing in the log tells those apart: the tracker learns the bonus by comparing
  with the simulator (combat-trigger-order.md, section 5).
- **Stat changes:** an `ActionUpdateCard` with the new stats (see the line format above), usually after a `PlayFX`
  from the card that caused it. Damage isn't followed by an update: the replay subtracts each `ActionDealDamage`.
- **Who did what:** `ActionPlayFX` names the card behind an effect and its target(s). A random pick (Wretched Mummy,
  Ancient Sarcophagus, Jack's Jumping Beans, a spell's target) is an effect with a single target; an effect on
  several targets at once (Falling Stars, Earthquake) lists them all, separated by commas. Damage from treasures and
  spells is credited to the owner's hero in `ActionDealDamage`, but the `PlayFX` before it names the treasure or spell.
- **Deaths:** `ActionDeath` for each character that dies, before its Last Breath effects.
- **Where a new character came from:** its `ActionCreateCard` doesn't say. The effect shown on it right after does, for
  Mordred (`FX_UNIQUE_MORDRED_SUMMON Mordred --> the card`), Captain Croc, Mirror Mirror, Phoenix Feather, Romeo and
  The Great Pumpkin (`FX_UNIQUE_<NAME>_SUMMON`), Trojan Donkey (`FX_GENERIC_SUMMON_JUMPING`, also Princess Peep's Sheep
  and the Pigs) and Polywoggle (`FX_GENERIC_TRANSFORMATION Polywoggle --> the card`). Every other summon shows
  `FX_GENERIC_SUMMON` (now and then nothing), and the line before it tells: `FX_GENERIC_LASTBREATH` or
  `FX_GENERIC_SLAY` from the card that summons (a golden Southern Siren's two copies follow one Slay effect; a Slay
  triggered twice shows it twice). A Time Flies from the hand has nothing that announces it, and neither has the
  Reduplicator's copy, which comes right after the first summon. `log_parser.FightArrivals` reads this.
- **The end:** `ActionBrawlComplete`, then the damage to the loser's hero (an `ActionDealDamage` from the winner's
  hero), which belongs to no fight step.

### What the log does *not* give

- **Opponents' hands and shops.** Opponents' cards appear only on their fight boards. The tracker infers part of a
  hand from what a fight reveals: a Time Flies that summoned itself from it, or the card Mordred summoned
  (`RevealedHands`). Before and during a later fight that is a guess (the card may have been sold); after a fight only
  what came out of the hand in it counts.
- **What a Captain Croc holds.** A fight board shows only the Croc. `log_parser.Crocs` follows your Crocs from the
  Croc Bait cast (each card it removes, then the Croc made in its place; one cast can swallow several, and the
  `ActionCastSpell` target is only one of them), through triples and upgrades, matches them to the fight board by
  slot or hand place, and learns any Croc, an opponent's included, from what its Last Breath summons. The shop shows a
  card's stats with what the board lends it; `log_parser.ShopSide` keeps your side as the shop shows it, to take that
  off a swallowed card. The stats shown don't change until a cast is done, so the board that lent them is the one at
  the `ActionCastSpell`. **Each shop phase creates your whole side again** (all but the hero), and a card that is gone
  may have had no `ActionRemoveCard`: start over from there. A fight with a Croc whose contents are unknown has no
  odds; once every such Croc has come out, the odds are worked out again (hindsight). **A spell cast twice** (Wand of
  Weirding, Forking Rod) logs one `ActionCastSpell`: the second cast shows only in what it does (Croc Bait: the
  Croc it made removed and another made; Evil Twin: a second copy).
- **The spells cast this round.** A fight board shows the last spell cast at most, but every one cast that round that
  acts in the brawl does. `log_parser.ShopSide` keeps yours. A spell you buy has an `ActionCastSpell` and moves from
  the Shop to the Spell zone; one that Genie's Wish or Loki casts is only created there (`ActionCreateCard ...:Spell[0]`),
  and Wand of Weirding and Forking Rod don't repeat it ([TO-020](combat-trigger-order.md)).
- **Your own hand on the fight board.** The fight boards never include a hand. `HandTracker` follows your hand
  through the shop phase and adds it. A hand holds 4 cards. **Each shop phase creates the whole hand again**, and a card
  can leave it with no `ActionRemoveCard` (one that turned into another card): start over from there, or it stays for the
  rest of the game (croc-bait-eleven round 15 had a fifth card). Checked on all our logs: of 1,712 cards held at the end
  of a fight, the 25 that weren't created again had all left unseen.
- **Your own hero at fight start.** The revived client re-creates every card at fight start except the local
  player's hero, so `add_missing_heroes` fills it in.
- **The order of tied players in the portrait strip.** Players on the same health share a `Place`, and the
  game's tie order isn't logged. Gold, then seat, fits most ties but not all. The tracker reads the order off the
  screen (section 2).
- **Treasure choices.** They are hidden (`UNKNOWN`).
- **Hero skins.** These are logged under the skin's name (`DragonSculptor` for Geppetto). `asset_utils.skin_mapping`
  maps the known ones by hand.

### Sensitive data in the log

- `Session Ticket: <hex>`, once per game. This is the login token, and it has the same value as the
  `SessionId`. Log sharing replaces both with `s` plus a SHA-256 prefix.
- `Login Success: PlayFabID: <16 hex>`, once per launch. This is a permanent account id. Log sharing replaces it the
  same way. Releases up to 4.20.0 didn't, but it only reached the server through "Send logs", since a game's own
  slice of the log starts after it.
- Every player's name and 32-hex account id, the game server's IP, and the Steam install path.

The issue templates and README ask users to delete the `Session Ticket` line before posting a log by hand.

## 2. Record files: `record_<guid>.txt`

These sit in the same folder, one per game (one per `ActionConnectionInfo`, including a game left at the hero pick
and the tutorial), and are **never deleted by the game**. Files from 2023 are still on disk. The tracker reads them to
add games it didn't see to the match history (`record_import.py`, see below). Checked in December 2026 against 59
files (2 from the original servers in April 2023, 57 from the revived game), with `Player-prev.log` and the tracker's
own `stats.csv` and match files for the same games as ground truth.

**Preamble.** One line of text:

```
ClientVersion:[0.74.16]|TransportVersion:[0.16.9]|CardDatabaseVersion:[cardFile_1667806682820_set1only]
```

All 59 files have exactly this line. The reader goes by the **transport version** (the network protocol's, which the
binary layout follows) and skips files with any other one.

**Body.** A stream of the same actions the text log shows as `[RECV]` lines, back to back, with no length prefix and
no end marker (a game still being played, or one the client left, just stops). Each action is:

- a 2-byte little-endian action id (the numbers below; 0x25 is the highest seen);
- an 8-byte timestamp. **Always 0 in the revived game's files** (a counter 1, 2, 3... in the 2023 ones), so the time
  of a game comes from the file's modification time, which is when it ended;
- its fields: little-endian int32s, strings as an int32 count of UTF-16 code units and then UTF-16LE text, card
  instances as a 16-byte GUID.

Only three actions are read, and the reader **scans** for them rather than walking every action: most other layouts
(cards, fx, emotes) aren't decoded, and one wrong guess would lose the rest of the file. A candidate is accepted only
if every field is in range, its strings are well formed and another action (or the end of the file) follows it.

| Id | Action | Layout |
|---|---|---|
| 0x01 | `ActionConnectionInfo` | strings SessionId, BuildId (`0.74.16\|Atlantis`), ServerIP, CardDatabaseVersion. The old struct in this repo didn't have the last one. On the original servers SessionId was a GUID with dashes and BuildId another GUID |
| 0x02 | `ActionAddPlayer` | a player block |
| 0x13 | `ActionEnterResultsPhase` | your player block, then int32s unknown (0), Placement, Dust, Rank (the MMR change, signed), Crowns, WinOfDay, unknown (0), then your final board (an int32 count and cards), not read |

The card actions below are decoded by `parsers/record_actions.py`, which the tracker doesn't use yet (it is for reading
games, fights included, that only a record file still has; run it with `python -m sbbtracker.parsers.record_actions
<record file> [--validate-log <Player.log>]`). It scans the same way, and accepts a GUID-only action only for a card
created earlier in the file, by an `ActionCreateCard` or a player block: your own hero gets no `ActionCreateCard`.
Checked in December 2026 against the text logs of 4 games: all 11,625 card actions decoded, in order, and nothing
else. A text log's `Name<uid>` is the first 4 bytes of the card's GUID read as a little-endian number.

| Id | Action | Layout |
|---|---|---|
| 0x0b | `ActionCreateCard` | GUID, int32 template id, 8 bytes whose last is the zone (1 Char, 2 Spell, 3 Treasure, 4 Hero, 5 Hand, 6 Shop), int32s slot, cost, attack, health, then more, including the owner's account id string. Opponents' heroes are created in zone 4 at each fight |
| 0x0c | `ActionRemoveCard` | GUID |
| 0x0d | `ActionMoveCard` | GUID, then the new place (not decoded) |
| 0x0e | `ActionCastSpell` | the spell's GUID, the target's GUID (all zeros for none) |
| 0x17 | `ActionPlayFX` | source GUID, the fx name (string), a byte, an int32 count of targets, their GUIDs |
| 0x1b | `ActionDeath` | GUID |

A **player block** is int32s Health, Gold, XP, NextLevelXP, Level, Place, Wins, Treasures; an int16 alignment (0x7FFF
for none, 0x0C seen for Evil); the account id (32 hex digits, or `bot-N`) and the display name, as strings; a byte 1;
the hero card's GUID; and the hero's int32 **template id**, which is the `UUID` column of `assets/CardFile.txt` (51 =
Geppetto). It has no "you" marker; the results phase is only sent for your own player, which is how the reader tells
which player you are. Your starting hero is the hero of your first `ActionAddPlayer`, your ending hero the one in the
results.

**What they don't say.** There is no matchmaking queue in the file, so the mode is worked out:

- every other player a bot (`bot-N`): **Practice**. Note that the revived game fills ranked lobbies with a bot or two
  when it is short of players (4 of the 31 revived-game ranked games here, all with MMR changes). Live tracking
  calls those games Practice, because it marks a game with *any* bot, so they were left out of the history unless
  practice games are saved;
- more than 8 players, or a placement past 8: **SBB99** (not seen in these files);
- an MMR change: **Ranked**;
- anything else (8 humans, no MMR change) could be a group lobby or a ranked game that happened to change nothing,
  and is saved with the unknown mode `-`. The three games like that here look like group lobbies (6th and 8th
  places with no change), so they're left out when "Don't save group lobbies" is on.

The tutorial (your hero is Iggy, `SBB_HERO_TUTORIALHERO`, against bots) is never imported.

**Game ids.** The revived server keeps one SessionId for a whole client launch, and the tracker saves the launch's
first game as `SessionId` and later ones as `SessionId-N` (`GameIds`, which counts ConnectionInfo lines in the log).
A record file has only the bare SessionId, so the importer numbers the files of each SessionId by their modification
time. On this machine 8 of the 9 games the tracker had recorded got the same id that way. In one launch the tracker's
numbers were one higher than the files' (a ConnectionInfo without a record file, or an older tracker version), so
duplicates are also found by result: the same starting hero, ending hero and placement, a day or less apart, in the
same launch. A game whose id is already taken by a different game is saved as `<id>-record`.

**How the import runs** (`record_import.py`). At every start, a background thread reads the first bytes of every
record file (its SessionId, for the numbering) and the whole of each file not dealt with yet; the games are then
added on the UI thread, against the history as it is then, each placed in date order, and `stats.csv` is saved once.
The same rules as live tracking decide what is saved (practice, SBB99, group lobbies; nothing while "Save match
results" is off). `record-import.json` remembers each file's outcome, so a match deleted from the history doesn't come
back. Files of the launch the current `Player.log` holds are left to the log reader (which records them with their
boards) and picked up after the game's next launch if it didn't. "Reimport Stats" in Settings goes through every
file again, deleted matches included. Only results are imported: these games have no match file (boards).

The first run on one machine: 59 files, 24 games added, the 9 already tracked recognized, 23 not saved (practice and
possible group lobbies, with that machine's settings), 2 unfinished, 1 tutorial, none unreadable. Reading all 59
files (26 MB) takes about half a second.

## 3. The screen and Windows

All of this is Windows-only (pywin32 and ctypes). Elsewhere the overlay has no game window to follow.

| What | How | Code |
|---|---|---|
| The game window | `FindWindow("UnityWndClass", "Storybook Brawl")` | `sbb_window_utils.get_sbb_window` |
| Its client area in screen pixels | `GetClientRect` and `ClientToScreen`, every 0.5 s on `SBBWindowCheckThread` | `get_sbb_rect` |
| The display scale of its monitor | `MonitorFromWindow` and `GetDpiForMonitor`. The game window itself always reports 96 | `get_sbb_scale` |
| Whether the game is in front | `GetForegroundWindow` (the game or the overlay counts) | `sbb_is_visible` (the "hide overlay in background" setting) |
| Mouse position | `QCursor.pos()`, every 100 ms, only while hovers can show something | `MouseDetectionPoller` |
| The portrait order | A `BitBlt` of the top 8% of the game's client area from the desktop. Each portrait is matched against crops of the card art of the heroes in the lobby (`numpy`) | `portrait_order.py` |
| Hide or show the overlay | `RegisterHotKey(Ctrl+Alt+H)` | `utils/hotkey.py` |

**Screen geometry is measured, not read.** The positions of the portraits (centered, `0.0936 × height` apart), the
hero pick cards (`0.322 × height` apart) and the overlay's default spots are constants, measured by hand on
particular window sizes. They're kept as fractions of the game's height. If the game's layout changes, they need
measuring again. The screenshot is taken only when you hover a portrait after the standings have changed, and it
never leaves the machine.

## 4. Data and art we ship

| What | Where | Source | Notes |
|---|---|---|---|
| Card database | `assets/CardFile.txt` | The original SBBTracker, last updated Dec 2022 for patch 74.13. The upstream doesn't say how it was made | Columns are `UUID\|Id\|InPool\|Name\|Cost\|Level\|Attack\|Health\|Game Text\|Golden or regular\|Type\|Subtypes\|Keywords`. Keyed in code by **name without spaces**, which maps the log's names to ids such as `SBB_CHARACTER_MEDUSA`. Every card name in the 0.74.16 logs checked is in it |
| Card art | `cards/<Id>.png` (**not in git**, gitignored) | Copied from an install of the original v4.16.1. The installer and portable zip ship it | Made from Good Luck Games' art by `tools/resize_card_art.py` (masks, borders and scaling, using opencv). The source art pack isn't in the repo |
| UI art | `assets/*.png` (borders, orbs, masks, icons) | The original tracker | Some is drawn after the game's own art. See `StorybookBrawl.md` |
| Hero skin names | `asset_utils.skin_mapping` | Collected by hand | A skin not in the map shows as an unknown card |
| Card behavior in fights | `sbbtracker/SBBBattleSim/rust/fight/src/combat/` | Hand-written ([our fork](https://github.com/JakeMountain/SBBBattleSim), `rust/README.md`) | A card it doesn't play **fights as plain stats** (a character) or **does nothing** (a treasure, spell or hero), silently. See "Cards the simulator doesn't play" below |

Storybook Brawl's card art and graphics are © Good Luck Games (see `StorybookBrawl.md`).

### Cards the simulator doesn't play

The simulator takes each character's attack and health **as logged at the start of the fight**. Those already
include everything done in the shop: "this brawl" buffs such as Blaze of Glory (checked in a log: the target
fought at its buffed attack), permanent buffs, auras, Boiling Beaker. So the simulator has to play a card only if it does
something *during* the fight. The ones in the pool that it leaves out on purpose (`SHOP_ONLY` in `rust/fight/src/combat`):

- **No fight effect, nothing missing:**
  - spells: Blaze of Glory (cast in the shop, already in the stats);
  - treasures: Big Book of Spells, Skip's Skipping Stone, Krampus' Sleigh (it acts after a won fight);
  - Boiling Beaker, and the hero Potion Master. They buff when a spell is cast *directly on a character*. None of
    the spells the simulator casts during a fight target a character;
  - heroes whose powers are shop-only: Hoard Dragon, Apocalypse, Goldilocks, Gwen, King Midas, Loki, Mad Catter,
    Mask, Morgan le Fay, Pan's Shadow, Peter Pants, Phoenix Angel, Pied Piper, Puffy, Rumplestiltskin, Sharebear,
    Sir Galahad, Skip the Time Skipper, The Cursed King, The Headless Horseman (Kidnap's copy arrives after the
    fight), The Sphinx, Wonder Waddle, Xelhua and Zippee the Zombee.
- **Played, though easy to miss:** Grandmother as the Big Bad Wolf ("your characters have +5/+5"). The logged stats
  include it; a character summoned during the fight gets it too.
- **Fixed in this review:** Hermes' Magic Beans ("You attack first this brawl") now counts toward who attacks first,
  like Hermes' Sandals.

The list above was sorted by hand from `CardFile.txt`'s card text. `tests/test_card_coverage.py` keeps it honest: it
fails for an in-pool card that the simulator neither plays nor lists as doing nothing in a fight.

## 5. What the tracker keeps and sends

**On disk**, in `%APPDATA%\SBBTracker`:

| File | Holds |
|---|---|
| `stats.csv` | Match history: one row per game (`StartingHero, EndingHero, Placement, Timestamp, +/-MMR, SessionId, Mode, AccountId`). `AccountId` is the account you played on, blank when it isn't known: see *Accounts* below |
| `backups/backup_YYYY-MM-DD.csv` | A copy of `stats.csv` from each day the tracker ran. About the last week's are kept |
| `backups/matches_YYYY-MM-DD.zip` | A zip of every `matches/*.json` and `matches/*.log.gz`, made once a day at start-up (and by the Backup Stats button, and just before "Delete all stats"). The last 7 are kept. To restore, unzip into `matches/` |
| `history.db` | A SQLite index of the two sources above (`sbbtracker/history_index.py`): matches, fights, boards and their units, so questions like "win rate with this unit on my board" are one query. **Derived, never the source of truth**: it is rebuilt at start-up (in the background) when it is missing, its schema version changed, or `stats.csv` or the match files no longer match the signature it was built from (sizes and mtimes). Deleting it is always safe. Matches saved before 4.21 are indexed with `board_format` 1 (log names, hero level 0), so queries can leave them out. Schema version 2 also holds what the unit statistics (`docs/specs/unit-stats.md`) need: each fight's `result` (for a match saved without results, worked out from the health history, with `result_source = 'inferred'`), `opponent_kind` (`player` / `ghost`), and a `finals` table with every player's final board and place (`sbbtracker/fight_results.py`). Schema version 3 adds the luck meter's columns on `fights` (`docs/specs/luck.md`, `sbbtracker/luck.py`): `luck` (-1 to +1, where the real fight's margin ranks among the simulator's runs), `luck_basis` (`margin`, or `outcome` for a fight saved without `margins` or without its damage) and `health_luck` (the real margin minus the simulator's average, in health); all NULL for a fight with no result or no usable `sim-results` (an error, or none). Schema version 5 adds the luck shown since 2026-12-31: `hp_luck` (the damage the simulator expected you to take minus the damage you took), `expected_taken` and `hp_var` (the variance of `hp_luck`). Computed when a match is indexed, so old matches get the outcome basis. A match file that can't be parsed is skipped and logged |
| `matches/<game id>.json` | Per-game detail (about 35 KB): every fight's two boards plus `round`, the simulator's `sim-results` (the odds and average damage, and since 4.21 `margins`: a map from your margin in a simulated run, i.e. damage dealt if you won, 0 for a draw, minus damage taken if you lost, to how often it came up, about 30 entries; JSON keys are text), and the fight's `result` (`win`/`loss`/`draw`, from your side), `damage` and `opponent-kind` (`player`, or `ghost` when the opponent was already knocked out); every player's hero, health and XP by round; placement; mode and the matchmaking `queue`; your player id and display name. Since 4.21, `"board-format": 2`: the boards are exactly the simulator's input (`sbbtracker/sim_input.py`: `SBB_` ids, tribes, hero level), so a fight can be re-simulated. Older files hold the log's card names, hero level 0 and mostly no tribes, and no results. Written atomically. Deleting the match from Match History deletes its file. Backed up daily (see below) |
| `*.sbbfight` (anywhere the user saves it) | A shared fight (`sbbtracker/fight_file.py`): gzipped JSON, at most 256 KB, format version 1: the tracker's and simulator's versions, the fight's round, mode, heroes and result, the fight's log lines anonymized (players called Me and PlayerN, account ids numbered 1, 2, ..., no server address or ticket), the steps worked out when it was shared, and the sharer's optional title, note and name. Written by Share > Save as file, opened by double-click (the installer's file association), Open... or drag and drop. A second launch hands the file to the running tracker through `open-fight.txt` in this folder, which is read and deleted at once |
| `matches/<game id>.log.gz` | The game's own log (`sbbtracker/game_logs.py`), saved when the game ends so its fights stay replayable (`sbbtracker/fight_replay.py`) after the game has rotated `Player.log` away. Only the lines the parser reads (`[RECV]` events, matchmaking), the session ticket hashed, **player names left in**: about 25-30 KB per game. Local only: log sharing cuts its own copy out of `Player.log`, and anything shown or sent from this file (the fight replay's report, "save fight for a test") is anonymized first (`sbbtracker/fight_share.py`). Deleted with the match, and in the daily match backup |
| `record-import.json` | Which of the game's record files were already imported, and what became of each (added, already in the history, not saved, unfinished...). File names and outcomes only. Deleting it makes the next start look at every record file again, which can bring back deleted matches |
| `settings.json` | Settings, including `settings-version` for migrations |
| `logfile.offset` | How far into `Player.log` the tracker has read (pygtail) |
| `sbbtracker.log`, `sbbtracker-prev.log` | The tracker's own log, and the one from the run before (moved aside at each start) |
| `stats-damaged-<date>-<time>.csv` | A `stats.csv` that couldn't be read at start-up, copied before the first save replaced it. Never read or deleted by the tracker |
| `sbbtracker.lock` | Single-instance lock |
| `patch_notes.txt`, `error_board.json`, `last_combat.json` | Release notes for the update banner, a board the simulator failed on, and the last fight (the "Export last combat" button) |

**Accounts** (`sbbtracker/accounts.py`). Someone can have games of more than one account: another person on the same PC,
or an account from before the 2023 shutdown (those ids have 16 hex digits, the revived game's 32; seen on one PC so
far). Each game is saved with the account id of the log's results line, or of the record file it was imported from. The
`player-id` in the match files is the log's short reference made from the display name, not an account id. Games saved
before `AccountId` existed are worked out once, at the first start: by the record files and known games of the same
launch (one launch is one login), then by the display name in the match file if only one account had it. The rest stay
blank and count only under "All accounts". Combining accounts changes only the settings (`account-groups`), never
`stats.csv`.

**Over the network:**

- **GitHub's releases API**, every 2 hours and on "Check for updates". The installer is downloaded only when you
  click **Yes**, and it's checked against the asset's SHA-256 published by GitHub.
- **Log sharing** (off unless you opt in), to `https://sbbtracker-logs.pages.dev`. Each finished game's slice
  of `Player.log` and its match json are sent, anonymized by `sbbtracker/anonymize.py`:
  - the session ticket, SessionId and your PlayFab id are hashed;
  - every player's name becomes `Me` or `PlayerN`, the same way in the log and the match json;
  - every account id is hashed (bots keep `bot-N`);
  - the server IP becomes `0.0.0.0`;
  - the match json drops your display name.

  "Send logs" sends the whole `Player.log`, `Player-prev.log`, `sbbtracker.log` and `sbbtracker-prev.log`, anonymized the same way. The
  server is in `server/log-upload`. Up to 4.20.0, names, account ids and the IP were sent as they were.
- Nothing else. The original tracker's sbbtracker.com upload is gone, and its setting does nothing.
