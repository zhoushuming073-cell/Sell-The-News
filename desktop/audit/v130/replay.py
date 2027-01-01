"""Offline full article replay on user-owned snapshots. Uses only loopback Ollama.
Do not copy article text, raw prompts, or issuer labels into the report.
"""

import argparse
import json
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import triage


def replay(db, watch, mode):
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    cached = con.execute("select body from cache where id='wire:tickers'").fetchone()
    if not cached:
        raise ValueError("SEC ticker map unavailable")
    docs = [
        json.loads(row[0])
        for row in con.execute(
            "select body from news where json_extract(body,'$.providerText') is not null order by published desc,id"
        )
    ]
    con.close()
    pool = [n for n in docs if watch.intersection(n["symbols"])]
    print("watch stories with provider text", len(pool))
    # Separate DB but shared inference locks and Ollama server.
    with tempfile.TemporaryDirectory() as directory:
        for key in ("manual.lock", "ollama.lock"):
            (Path(directory) / key).symlink_to(e.ROOT / key)
        with patch.object(e, "ROOT", Path(directory)):
            e.store("wire:tickers", json.loads(cached[0]))
            e._worker.auto = True
            for n in pool:
                if mode == "outcomes" and not re.search(
                    r"\b(?:fines?|fined|ordered to pay|court|appeal|ruling|penalty|deliver(?:s|ed)|installs?|bankruptcy|trial results)\b",
                    n["title"],
                    re.I,
                ):
                    continue
                if triage.pressure() >= 2 or e.battery_delay() < 0:
                    print("paused for resources, incomplete")
                    return
                started = time.monotonic()
                try:
                    with patch.object(
                        e.pages,
                        "acquire",
                        return_value=dict(
                            host="Alpaca", text=n["providerText"], textId="offline"
                        ),
                    ):
                        b = e.translate(n, sorted(watch.intersection(n["symbols"])))
                    for v in b["event"]["perEntity"].values():
                        if v.get("direction") is not None:
                            assert (
                                v["verifiedSpan"] and v["evidence"] in n["providerText"]
                            )
                        print(
                            v.get("mechanism") or "未确认",
                            v.get("direction"),
                            round(time.monotonic() - started, 2),
                            flush=True,
                        )
                except (ValueError, KeyError, RuntimeError) as exc:
                    print(type(exc).__name__, "no vote", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument(
        "--settings", type=Path, default=e.ROOT.parent / "settings.json"
    )
    parser.add_argument("--mode", choices=["outcomes", "all"], default="outcomes")
    args = parser.parse_args()
    watch = set(json.loads(args.settings.read_text())["watch"]) - {"SPY", "QQQ"}
    replay(args.snapshot, watch, args.mode)
