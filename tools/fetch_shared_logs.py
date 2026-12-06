"""Download the logs users have shared (see server/log-upload) into a folder.

usage: python tools/fetch_shared_logs.py <out dir>
The admin token is read from the SBBTRACKER_LOGS_TOKEN environment variable, never from the command line.
Files land in <out dir>/<kind>/<client id>/<ref>/<name>. Only uploads newer than the last run are fetched.
"""
import gzip
import os
import sys
from collections import defaultdict
from pathlib import Path

import requests

BASE = "https://sbbtracker-logs.pages.dev/api/v1/admin/uploads"


def main():
    out = Path(sys.argv[1])
    token = os.environ.get("SBBTRACKER_LOGS_TOKEN")
    if not token:
        sys.exit("Set SBBTRACKER_LOGS_TOKEN to the admin token first.")
    headers = {"Authorization": f"Bearer {token}"}
    marker = out / ".last-id"
    after = int(marker.read_text()) if marker.exists() else 0
    rows = []
    while True:
        page = requests.get(BASE, params={"after": after}, headers=headers, timeout=60)
        page.raise_for_status()
        page = page.json()
        if not page:
            break
        rows += page
        after = page[-1]["id"]
    files = defaultdict(dict)
    for row in rows:
        files[(row["kind"], row["client_id"], row["ref"], row["name"], row["parts"])][row["part"]] = row["id"]
    written = 0
    for (kind, client, ref, name, parts), ids in files.items():
        if len(ids) != parts:
            print(f"skipping {kind}/{ref}/{name}: {len(ids)} of {parts} parts so far")
            continue
        packed = b"".join(requests.get(f"{BASE}/{ids[n]}", headers=headers, timeout=120).content for n in range(parts))
        target = out / kind / client / ref / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(gzip.decompress(packed))
        written += 1
    out.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(after))
    print(f"{len(rows)} new upload parts, {written} files written to {out}")


if __name__ == "__main__":
    main()
