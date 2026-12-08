"""
Make a test log from a real Player.log: only the lines the parser reads, anonymized (sbbtracker/anonymize.py), and
gzipped. Check the result before committing it: nothing in it should identify anyone.

    venv/Scripts/python tools/make_fixture_log.py Player-prev.log tests/fixtures/logs/ranked-2games.log.gz --games 2
"""
import argparse
import gzip
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sbbtracker.anonymize import FIXTURE_LINES, fixture  # noqa: E402


def first_games(text: str, games: int) -> str:
    """The log up to the start of game number `games` + 1 (counting ActionConnectionInfo lines)."""
    lines = text.splitlines(keepends=True)
    seen = 0
    for i, line in enumerate(lines):
        if "[ActionConnectionInfo]" in line:
            seen += 1
            if seen > games:
                end = i
                if end > 0 and "REQUEST MATCHMAKER FOR" in lines[end - 1]:
                    end -= 1  # leave the next game's matchmaking line out too
                return "".join(lines[:end])
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--games", type=int, default=1)
    args = parser.parse_args()
    text = args.log.read_bytes().replace(b"\r\n", b"\n").decode("utf-8", errors="replace")
    kept = "".join(line for line in text.splitlines(keepends=True) if line.startswith(FIXTURE_LINES))
    out = fixture(first_games(kept, args.games))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(args.out, "wt", encoding="utf-8", newline="\n") as f:
        f.write(out)
    print(f"{args.out}: {out.count(chr(10))} lines, {args.out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
