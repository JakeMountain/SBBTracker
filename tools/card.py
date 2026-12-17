"""
Looks a card up in the tracker's card database (assets/CardFile.txt, regular and golden text) and in Hatball Fork's
rulings (docs/reference/hatball/rulings.json, refreshed by tools/fetch_hatball.py).

    venv/Scripts/python tools/card.py "black prism"
    venv/Scripts/python tools/card.py "crystal ball"

Names match case-insensitively, ignoring spaces and punctuation. An exact name wins; otherwise any name containing the
query is shown, so "prism" finds Black Prism.
"""
import argparse
import json
import re
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CARD_FILE = REPO / "assets" / "CardFile.txt"
RULINGS_FILE = REPO / "docs" / "reference" / "hatball" / "rulings.json"
COLUMNS = ["uuid", "id", "in_pool", "name", "cost", "level", "attack", "health", "text", "version", "type",
           "subtypes", "keywords"]
WIDTH = 100


def key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def load_cards(path=CARD_FILE):
    rows = []
    with open(path, encoding="utf-8-sig") as file:
        next(file)  # header
        for line in file:
            line = line.rstrip("\r\n")
            if line:
                fields = line.split("|")
                if len(fields) != len(COLUMNS):
                    raise ValueError(f"{path.name}: expected {len(COLUMNS)} columns, got {len(fields)}: {line[:60]}")
                rows.append(dict(zip(COLUMNS, fields)))
    return rows


def load_rulings(path=RULINGS_FILE):
    return json.loads(path.read_text(encoding="utf-8"))


def lookup(query, cards=None, rulings=None):
    """Returns one dict per matching card name: {"name", "cards" (CardFile rows), "rulings" (Hatball list)}."""
    cards = load_cards() if cards is None else cards
    rulings = load_rulings() if rulings is None else rulings
    wanted = key(query)
    if not wanted:
        return []
    names = {}
    for row in cards:
        names.setdefault(key(row["name"]), row["name"])
    for name in rulings:
        names.setdefault(key(name), name)
    matches = [k for k in names if k == wanted] or [k for k in names if wanted in k]
    results = []
    for k in sorted(matches, key=lambda k: names[k]):
        ruling_name = next((name for name in rulings if key(name) == k), None)
        results.append({
            "name": names[k],
            "cards": [row for row in cards if key(row["name"]) == k],
            "rulings": rulings[ruling_name] if ruling_name else [],
        })
    return results


def format_result(result):
    lines = [result["name"]]
    for row in result["cards"]:
        head = f"  {row['version']}: level {row['level']}, cost {row['cost']}, {row['attack']}/{row['health']}, {row['type']}"
        if row["subtypes"]:
            head += f" ({row['subtypes']})"
        if row["keywords"]:
            head += f", keywords: {row['keywords']}"
        lines.append(head + f"  [{row['id']}]")
        text = " ".join(re.sub(r"<[^>]+>", " ", row["text"]).split()) or "(no game text)"
        lines += textwrap.wrap(text, WIDTH, initial_indent="      ", subsequent_indent="      ")
    if not result["cards"]:
        lines.append("  (not in CardFile.txt)")
    if result["rulings"]:
        lines.append(f"  Hatball Fork rulings ({len(result['rulings'])}):")
        for ruling in result["rulings"]:
            lines += textwrap.wrap(ruling, WIDTH, initial_indent="    - ", subsequent_indent="      ")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description="Look up a card's text and Hatball Fork rulings.")
    parser.add_argument("query", help='card name or part of one, e.g. "black prism"')
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    results = lookup(args.query)
    if not results:
        print(f'No card named like "{args.query}".')
        return 1
    for index, result in enumerate(results):
        if index:
            print()
        print("\n".join(format_result(result)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
