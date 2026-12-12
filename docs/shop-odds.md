# Shop odds

Every card the shop offered, from game logs, in a form you can search: for working out how the shop draws, and
whether a game's shops were lucky.

```
venv/Scripts/python tools/shop_draws.py --csv        # build: your logs + shared logs -> ../data/shop-draws.sqlite (+ CSVs)
venv/Scripts/python tools/shop_odds.py tiers         # what each level's shop is made of
venv/Scripts/python tools/shop_odds.py card "Lady of the Lake"   # chance per roll; rolls for a 50% / 90% chance
venv/Scripts/python tools/shop_odds.py luck Juliet Hercules      # your last game: lucky or not?
```

The data set lives outside the repo (`sbb-tracker/data/`), because it is built from players' shared logs. Rebuild it
when more logs come in: it takes about 2 seconds. Open the `.sqlite` file in any SQLite browser (DB Browser for
SQLite, the VS Code SQLite extension, Python's `sqlite3`), or the CSVs in a spreadsheet.

## What's in it

Built in December 2026 from 51 games (4 from this machine, 47 shared by 6 players): 3,057 refreshes and 15,304 cards
drawn.

**A draw** is a card created in your shop that gets the `FX_SHOPROLL_ENTER` effect straight after. That leaves out
cards kept by a freeze (sent again at the start of a turn, with no effect) and cards other cards put in the shop
(Lonely Prince's Frog Prince). Only your own shop is in a log: opponents' shops are never sent.

**A refresh** is one batch of draws. Its `trigger` is `turn` (the start of a turn), `roll` (a paid roll) or
`spell:<Name>` (a refill after a cast, or a spell's own shop, such as Drink Me Potion's or Masquerade Ball's). Crystal
Ball makes 412 of the 414 refills after a cast. Drink Me Potion's cast is followed by an ordinary `ActionRoll`; that
roll is the spell's, not a paid one (`SPELL_ROLLS`).

**Modifiers**: these heroes, treasures and spells change which cards can be offered, or how many. Each refresh lists
the ones in play (`modifiers`), and `normal` / `normal_spells` mark the plain refreshes: trigger `turn` or `roll`,
and no modifier for that kind of card. Use only those for odds.

| Modifier | Effect | Kind |
|---|---|---|
| Staff of the Old Toad (treasure) | no level 2 or 3 characters | characters |
| Pan's Shadow (hero), from level 4 | no level 2 or 3 characters | characters |
| Goldilocks (hero) | the next whole shop after a level up is all characters of your level. A turn with a frozen card isn't whole, so it waits for the next roll (8 of 8 such shops in the data) | characters |
| Pied Piper (hero) | an extra Animal | characters |
| The Fates (hero) | a turn's first shop includes the destined character (one card reappears up to 6 times a game) | characters |
| Fool's Gold (treasure) | no spells | spells |
| Big Book of Spells (treasure), Potion Master (hero) | an extra spell | spells |
| The Sphinx (hero), at 20 Health or less | an extra spell | spells |

Effects on stats, cost or golden (Fairy Tail, Embiggening Stone, Excalibur, Mad Catter...) don't change what is
offered, so they aren't modifiers. **Quest characters** (Cinder-Ella, Brave Princess, Princess Wight, The Nutcracker,
Lancelot, Hercules) are never offered again once you've bought one: in the data, none was drawn after its buyer
bought it. `refreshes.quests_bought` lists the ones you had bought by each refresh.

## Tables

| Table | One row per | Columns |
|---|---|---|
| `cards` | card in CardFile.txt (regular) | `card` (log name, no spaces), `name`, `card_id`, `type`, `tier`, `in_pool`, `quest` |
| `games` | game | `game` (a hash, no names), `source` (own/shared), `queue` (shared logs only), `hero`, `rounds`, `refreshes`, `draws` |
| `refreshes` | batch of draws | `refresh`, `game`, `round`, `level`, `trigger`, `characters`, `spells`, `golden`, `kept`, `hero`, `treasures`, `quests_bought`, `modifiers`, `normal`, `normal_spells` |
| `draws` | card drawn | `refresh`, `game`, `round`, `level`, `trigger`, `slot` (0-4 characters, 5-6 spells), `card`, `type`, `tier`, `golden`, `quest`, `normal`, `attack`, `health`, `cost` |

A golden card with its own name (Triply) is stored as its regular card (Dubly), with `golden = 1`.

## What the data says so far

These are the rules `shop_odds.py` works from. Check them again as the data grows.

1. **Each slot is drawn on its own.** A refresh can show the same card twice, as often as independent draws would
   (e.g. level 6, 5 slots: 97 refreshes with a repeat against 84 expected; level 5: 37 against 52; level 3: 80
   against 70).
2. **Within a tier, every card is equally likely.** The per-card counts spread as chance would (e.g. tier 4 at level
   6: 29 to 60 per card, 45 expected).
3. **Every tier up to your level can be drawn; no higher tier can.** Per card, tiers 2-5 come up equally often at
   levels 2-5, so a tier's share is its number of cards over the pool's (level 5: 25.5/25.2/31.5/17.9% against
   25.3/25.3/31.6/17.7%).
4. **Each character behaves as if it weighs 15 if tier 2-5 and 10 if tier 6**: the copy counts of the old shared pool
   (15 and 10, per players in 2021). That the game still uses those counts as weights is our inference, not
   confirmed by the developers. Level 6 measures 21.8/23.7/27.2/15.7/11.6% against 22.5/22.5/28.1/15.7/11.2%
   from the weights (chi-square 5.8, 4 df). Level 4 shows tier 4 a little high (40.7% against 38.5%, p ~ 0.05).
5. **There is no pool any more.** Cards you already hold 1-6 copies of appear at 0.92-1.09 times the expected rate,
   where a 15-copy pool would give 0.6-0.8, and the tier-6 share doesn't fall over a game.
6. **Shop size follows the round, not your level**: 3 characters in rounds 1-2, 4 in rounds 3-6, 5 from round 7, plus
   a spell (2,204 of 2,206 whole shops; the wiki's Shop page says the same). Not level or XP: Skip, the Time Skipper
   (+2 XP at the start) is level 3 in round 2 with 3 characters, and level 4 in rounds 5-6 with 4 (3 games); Peter
   Pants stays level 3 and still grows to 5.
7. **Shops with tiers taken out keep the rest's odds.** Staff of the Old Toad and Pan's Shadow shops at level 6 are
   54/27/19% tiers 4/5/6, against 50/29/21% from plain shops with tiers 2-3 removed.

From these: **a card's chance in one slot = its tier's share of the slots at your level ÷ the cards in its tier**,
taken from the data (so it carries findings 3 and 4 without a formula; the weights give the same within about 1.5 points). For a refresh with k slots, it is
1 − (1 − p)^k. `luck` adds these up over a game's plain refreshes: the expected number of shops the card was in,
and how likely it was to see it that rarely or that often.

The tracker's **Shop** tab shows these odds as a chart (`sbbtracker/shop_odds.py` is the model: tier sizes read from
CardFile.txt, level 6 characters weighted 2/3). Its **shop luck** (`sbbtracker/shop_luck.py`) takes a game you pick
and compares the copies the shop offered of the units on your board and bench with the model's expectation: a unit
counts while you hold a non-golden copy, every character slot of a covered shop is a chance, and the result is a
percentile. The log reader both use is `sbbtracker/shop_log.py` (this tool imports it from there).

A write-up of the rules, checked against the wiki and community sources, is at
https://claude.ai/artifact/RZnqNVnw6ryHTk1RSRCytt.

**Open questions**: why level 4 runs tier 4 high; what made 2 shops of 9 characters; whether spells are weighted
exactly equally (`tiers --spells`).

## Example queries

```sql
-- How often does each tier come up at level 5 (plain shops)?
SELECT tier, COUNT(*), ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
FROM draws WHERE type = 'Character' AND normal = 1 AND level = 5 GROUP BY tier;

-- Every shop that offered Lancelot, with what else was in it
SELECT r.game, r.round, r.level, r.trigger, group_concat(d.card, ', ')
FROM refreshes r JOIN draws d USING (refresh)
WHERE r.refresh IN (SELECT refresh FROM draws WHERE card = 'Lancelot') GROUP BY r.refresh;

-- One card's draws per level, against the slots drawn at that level
SELECT level, SUM(card = 'Juliet') AS juliet, COUNT(*) AS slots, ROUND(100.0 * SUM(card = 'Juliet') / COUNT(*), 2) AS pct
FROM draws WHERE type = 'Character' AND normal = 1 GROUP BY level;

-- Rolls per game, and how many shops each game saw at each level
SELECT game, level, SUM(trigger = 'roll') AS rolls, COUNT(*) AS refreshes FROM refreshes GROUP BY game, level;
```
