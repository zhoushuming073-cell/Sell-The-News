"""Compress dated name evidence offline, never infer past identities from current constituents."""

import csv
import gzip
import sys
from collections import defaultdict
from pathlib import Path

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from channels.security import NORMAL, board_kind, sec_kind

directory = Path(sys.argv[1]) / "portfolio19/identity/sources"
events = defaultdict(dict)


def ingest(s, day, rank, kind, name, src):
    row = (rank, kind, name, src)
    if row > events[s].get(day, ()):
        events[s][day] = row


with gzip.open(directory / "listings.tsv.gz", "rt") as f:
    for s, n, flag, r, src, dates in csv.reader(
        f, delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        kind, confidence = board_kind(s, n, flag, r, src)
        if kind == "unconfirmed":
            continue
        rank = (
            (4 if confidence == "high" else 2)
            + int(
                src
                in (
                    "nasdaqlisted",
                    "otherlisted",
                    "nasdaqlisted.txt",
                    "otherlisted.txt",
                    "symbols_valid_meta.csv",
                )
            )
            + int(kind not in NORMAL)
        )
        for d in dates.split(","):
            ingest(s, d, rank, kind, n, src)
with gzip.open(directory / "issuer_names.tsv.gz", "rt") as f:
    for s, n, c, d, obs in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
        kind = sec_kind(s, n)
        if kind != "unconfirmed":
            ingest(s, d, 1 if kind in NORMAL else 2, kind, n, "sec")
with gzip.open(root / "channels/evidence.tsv.gz", "wt", compresslevel=6) as f:
    for s in sorted(events):
        prior = None
        for day, (rank, kind, name, src) in sorted(events[s].items()):
            if prior and rank <= 1 and prior[0] > 1:
                continue
            row = rank, kind, name, src
            if prior != row:
                f.write(f"{s}\t{day}\t{kind}\t{name}" + "\n")
            prior = row
