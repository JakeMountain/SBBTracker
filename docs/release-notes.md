# Writing release notes

The notes on a GitHub release are also what the tracker shows every user in its "What's new" window. Write them for
a player who has never seen the repo, a pull request or the fight that revealed a bug.

## Rules

1. **Write about the tracker and the cards, not a person.** No "you", "your", "me" or "we". Say "a player's Croc",
   "the opponent's hand", "the side that attacks first". For an action, use the imperative: "Turn it off in Settings".
2. **Nothing from our side of the work.** No "found in the 2026-12-14 games", replay counts, test results, rule
   numbers (TO-044), class names or causes in the code.
3. **One change per bullet, one sentence if possible, two at most.** The first says what is different now. The second
   is for what a user needs to know or do, such as past scores changing.
4. **Say exactly what changed.** "Summons in the right order" and "related corrections" tell the reader nothing. Name
   the situation and the new result. If that takes too long, give the situation only.
5. **Only state what is known.** No "seems to" or "probably". Leave out what isn't confirmed, or give the part that
   is. Don't promise future work.
6. **No selling.** No "biggest update yet", "much more accurate" or "finally".
7. **Leave out what users can't notice:** refactors, tests, docs, build changes. Security fixes and changes to what
   data is read or sent always go in.

Thanking a contributor by the name they use publicly is fine: "Thanks to Flaweyy."

## Format

Use these sections, in this order, and leave out empty ones:

- `## New`: features that didn't exist before.
- `## Changed`: something that worked now works differently.
- `## Fixes`: bugs in the tracker itself (windows, overlay, history, updates).
- `## Simulator fixes`: combat the simulator got wrong. Keeping these apart makes it clear that the simulator changed,
  not the game.

Start each bullet with the card or feature in bold, then a colon: `- **Black Prism:** ...`. Use the names the game and
the tracker use. Put what affects the most users first. There is no introduction, and no install section: the README
covers installing.

## Before and after

| Before | After | Why |
|---|---|---|
| a fight where Southern Siren copied one of your Crocs no longer shows "simulator error" | a fight where Southern Siren copies a Captain Croc no longer shows "simulator error" | It happens to any player (rule 1) |
| Simulator fixes from the 2026-12-16 games: Time Flies hand stats, ... | One bullet per card | Readers don't know those games (rules 2 and 3) |
| Lightning Dragon: corrected which one attacks first when there are several | Lightning Dragon: with Dragons on both sides, those of the player who attacks first go first | Says what happens now (rule 4) |
| The game itself seems to have changed this in December, so ... | Fights from 2026-12-16 or earlier can show a mismatch in Fight Replay, because the game handled her differently then | States what the logs show (rule 5) |

## Example

The v4.28.2 notes, written to these rules:

```markdown
## Changed
- **Luck:** measured against the odds recalculated after a fight, when there are any, instead of the odds shown during it. Past scores are updated once, on the first start of this version, and some will change.

## Fixes
- **Time Flies:** Fight Replay and the after-fight odds no longer add a Time Flies to an opponent's hand when none came out in the fight.

## Simulator fixes
- **Captain Croc:** a fight where Southern Siren copies a Captain Croc no longer shows "simulator error". Characters that come out of a Croc have the right stats, including permanent gains from earlier fights.
- **Romeo:** Juliet returns with her own stats, without the bonuses she had when she died. Fights from 2026-12-16 or earlier can show a mismatch in Fight Replay, because the game handled her differently then.
- **The Great Pumpkin:** after its own summon, it summons for the characters that died in its slot, then for the rest in the order they died.
- **Mirror Mirror:** copies beside The World Tree get the Puff Puff bonus. A starting front-row character that Medusa turns to stone leaves a Statue copy.
- **Black Prism:** each character it casts on counts as a spell for Scion of the Storm.
- **Muerte:** the doubled Last Breath plays before a Time Flies comes out of the hand.
- **Echowood:** gains the stats that Wombats in Disguise and Tweedle Dee give to what they summon.
- **Phoenix Feather:** the Last Breath of a character it brings back uses the stats the character died with.
- **Lightning Dragon:** with Dragons on both sides, those of the player who attacks first go first.
- **Copycat:** its ability triggers after its own death has played out.
```

## Before publishing

- Search the draft for "you", "your", "we", "our", "my", "seems" and "probably".
- Check every bullet against its pull request: is it true for every user, and is it what was merged?
- Read it once as a player who has only seen the app. Cut whatever they would skip.
