# Hatball Fork reference

Card rulings, card data and rules sections from Hatball Fork, a community Storybook Brawl reference:
https://hatballfork.com/

- **Fetched:** 2026-12-25 (the site's last rulings update was Dec 23, 2026)
- **Refresh:** `venv/Scripts/python tools/fetch_hatball.py` downloads the site's data scripts and rewrites the JSON
  files in this folder. Then update the fetch date above.
- **Look up a card:** `venv/Scripts/python tools/card.py "black prism"` prints the card's text from
  `assets/CardFile.txt` (regular and golden) and the rulings for it from here.

`assets/CardFile.txt` stays the tracker's card database. Nothing in the app reads these files. They are for people and
agents working out how cards interact, which is mostly what the rulings are for.

## Files

- `rulings.json`: card name to a list of rulings. The useful one.
- `rulings-updated.json`: what changed in the site's last rulings update.
- `cards.json`: Hatball's card data (the site's own version of the card list).
- `rules.json`, `sections.json`: the rules pages (on the site: https://hatballfork.com/rules), and the section names and
  their slugs. "Order of effects", "Summon placement", "Types of bonuses" and "Support and Slay stacking" are the ones
  that matter for the simulator, and "Things I'm not sure about" lists what the site's authors don't know either.
- `keywords.json`, `themes.json`: the site's keyword summaries and home page themes.

A ruling is the site's authors' reading of the game, not the game itself. If the game logs disagree with a ruling, the
logs win. Don't edit these files by hand: the next refresh would overwrite the change, so note the disagreement in the
PR or the fix instead.
