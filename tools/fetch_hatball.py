"""
Downloads Hatball Fork's card data, card rulings and rules sections into docs/reference/hatball/ as JSON. Hatball Fork
is a community Storybook Brawl reference: https://hatball-fork.bookofheroessbb.workers.dev/ . Its pages load three
scripts that each assign JSON literals to window.NAME, and this tool turns each assignment into one file:

    venv/Scripts/python tools/fetch_hatball.py

    cards-data.js    window.CARDS                  -> cards.json
    rulings-data.js  window.RULINGS               -> rulings.json            (card name -> list of rulings)
                     window.RULINGS_UPDATED       -> rulings-updated.json    (what changed in the last update)
    site-data.js     window.HF_SECTIONS           -> sections.json
                     window.HF_KEYWORDS           -> keywords.json
                     window.HF_RULES              -> rules.json
                     window.HF_THEMES             -> themes.json

The file name is the window name, lower-cased, without the HF_ prefix. Top-level dicts are written with sorted keys;
lists keep the site's order. Each literal must be strict JSON (the site's are); a literal that isn't stops the run
rather than being guessed at. Nothing here is executed: the scripts are read as text.

Refresh the reference by running this again, then update the fetch date in docs/reference/hatball/README.md. Card
text for the tracker still comes from assets/CardFile.txt; this is for rulings and rules, and for reading by people
and agents. See tools/card.py for a quick lookup.
"""
import json
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

BASE_URL = "https://hatball-fork.bookofheroessbb.workers.dev/"
SCRIPTS = ["cards-data.js", "rulings-data.js", "site-data.js"]
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "reference" / "hatball"
USER_AGENT = "SBBTracker-tools"
ASSIGNMENT = re.compile(r"^window\.(\w+)\s*=\s*", re.M)


def fetch(name):
    request = urllib.request.Request(BASE_URL + name, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def extract(name, source):
    """Yields (window name, value) for each window.NAME = <json>; assignment in a script."""
    decoder = json.JSONDecoder()
    found = 0
    for match in ASSIGNMENT.finditer(source):
        try:
            value, _ = decoder.raw_decode(source, match.end())
        except ValueError as error:
            raise SystemExit(f"{name}: window.{match.group(1)} is not strict JSON ({error}); not guessing at it") from error
        found += 1
        yield match.group(1), value
    if not found:
        raise SystemExit(f"{name}: no window.NAME = ... assignments found; has the site changed?")


def output_name(window_name):
    return window_name.lower().removeprefix("hf_").replace("_", "-") + ".json"


def render(value):
    if isinstance(value, dict):
        value = dict(sorted(value.items()))
    return json.dumps(value, indent=1, ensure_ascii=False) + "\n"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for script in SCRIPTS:
        source = fetch(script)
        for window_name, value in extract(script, source):
            path = OUT_DIR / output_name(window_name)
            path.write_text(render(value), encoding="utf-8", newline="\n")
            size = len(value) if hasattr(value, "__len__") else 0
            print(f"{script}: window.{window_name} -> {path.name} ({size} entries)")
    print(f"fetched {date.today().isoformat()} from {BASE_URL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
