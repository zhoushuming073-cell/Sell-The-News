"""Freeze an independent accession list before evaluating either news or the SEC adapter."""

import argparse
import csv
import json
from pathlib import Path

FORMS = set(
    "8-K|6-K|10-Q|10-K|20-F|S-1|S-3|424B5|SC 13D|NT 10-K|NT 10-Q|25|40-F|DEF 14A".split(
        "|"
    )
)
FIELDS = "id symbol form items accepted url manualType manualDirection severity duplicateOf expected reviewer note".split()


def reference(folder):
    mapping = json.loads((folder / "tickers.json").read_text())
    for p in sorted(folder.glob("*.sec")):
        cik = int(mapping[p.stem]["cik_str"])
        rows = json.loads(p.read_text())
        accepted = 0
        for i, acc in enumerate(rows["accessionNumber"]):
            form = rows["form"][i]
            if form.removesuffix("/A") not in FORMS:
                continue
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{rows['primaryDocument'][i]}"
            yield dict(
                id=acc,
                symbol=p.stem,
                form=form,
                items=rows["items"][i],
                accepted=rows["acceptanceDateTime"][i],
                url=url,
            )
            accepted += 1
            if accepted == 6:
                break


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("capture", type=Path)
    ap.add_argument("output", type=Path)
    args = ap.parse_args()
    with args.output.open("x", newline="") as out:
        w = csv.DictWriter(out, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(reference(args.capture))
