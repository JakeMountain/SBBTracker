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
`spell:<Name>` (a refill after a cast, or a spell's own shop, such as Drink Me Potion's or Masquerade Ball's).

**Modifiers**: these heroes, treasures and spells change which cards can be offered, or how many. Each refresh lists
the ones in play (`modifiers`), and `normal` / `normal_spells` mark the plain refreshes: trigger `turn` or `roll`,
and no modifier for that kind of card. Use only those for odds.

| Modifier | Effect | Kind |
|---|---|---|
| Staff of the Old Toad (treasure) | no level 2 or 3 characters | characters |
| Pan's Shadow (hero), from level 4 | no level 2 or 3 characters | characters |
| Goldilocks (hero) | the next whole shop after a level up is all characters of your level. A turn with a frozen card isn't whole, so it waits for the next roll (8 of 8 such shops in the data) | characters |
| Pied Piper (hero) | an extra Animal | characters |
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
4. **Except tier 6, which is drawn about 0.7 times as often per card** (level 6: 11.6% of character slots against
   16.0% if it were equal; chi-square 63 on 4,100 draws). This holds across early and late rounds (10-13% throughout),
   so it looks like a fixed weight rather than a shared pool running out. Level 4 also shows tier 4 a little high
   (41.1% against 38.5%, p ~ 0.03); that one may be noise.
5. **Shops with tiers taken out keep the rest's odds.** Staff of the Old Toad and Pan's Shadow shops at level 6 are
   54/27/19% tiers 4/5/6, against 50/29/21% from plain shops with tiers 2-3 removed.

From these: **a card's chance in one slot = its tier's share of the slots at your level ÷ the cards in its tier**,
taken from the data (so it carries findings 3 and 4 without a formula). For a refresh with k slots, it is
1 − (1 − p)^k. `luck` adds these up over a game's plain refreshes: the expected number of shops the card was in,
and how likely it was to see it that rarely or that often.

**Open questions**: is the pool shared between players (do cards on others' boards show up less)? Do pool sizes
change with the lobby's tribes? Do spells follow the same rules (`tiers --spells`)?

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
