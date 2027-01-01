"""Check an actual signed macOS app, the historical signal pair and an offline Lab backup.

Use the Research Python environment so that the index updater has its dependencies.
The old SQLite backup must be a standalone file produced by sqlite3_backup.
No tests are run against the user's active feedback file or the original Lab.
"""

import argparse
import hashlib
import json
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

HOST = Path(__file__).resolve().parents[2]


def validate(condition, issue):
    if not condition:
        raise ValueError(issue)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def tree(path):
    return {
        f.relative_to(path).as_posix(): digest(f)
        for f in path.rglob("*")
        if f.is_file()
        and "__pycache__" not in f.parts
        and f.name not in (".DS_Store", "engine.py", "account.py")
    }


def records(file):
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        validate(
            db.execute("pragma integrity_check").fetchone()[0] == "ok", "Lab integrity"
        )
        return {
            key: db.execute(f"select * from {key} order by 1,2").fetchall()
            for key in ("docs", "versions", "results")
        }


def package(app, base, pair, backup, parent):
    resources = app / "Contents/Resources"
    plist = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    validate(
        plist["CFBundleIdentifier"] == "com.sellthenews.desktop", "wrong application"
    )
    validate(plist["CFBundleShortVersionString"] == "2.6.0", "wrong release")
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    runtime = resources / "Backtest"
    python = runtime / "runtime/bin/python3.13"
    for src, dest in [
        (HOST / "channels", resources / "channels"),
        (HOST / "lab", runtime / "lab"),
    ]:
        left, right = tree(src), tree(dest)
        validate(
            left == right,
            f"bundle content mismatch in {dest}: {set(left.items()) ^ set(right.items())}",
        )
        print(dest.name, len(left), "files matched")
    target = parent / "Reversal/v7"
    target.mkdir(parents=True, mode=0o700)
    for name in ("market.sqlite", "signals.sqlite"):
        src = pair / name
        validate(src.is_file(), name)
        subprocess.run(["/bin/cp", "-c", str(src), str(target / name)], check=True)
    shutil.copyfile(base / "source", parent / "source")
    lab = parent / "Lab/lab.sqlite"
    lab.parent.mkdir()
    shutil.copyfile(backup, lab)
    old = records(lab)
    env = {**os.environ, "STN_CHANNEL_BASE": str(parent), "STN_CHANNEL_TRACE": "1"}

    def call(py, args, payload):
        process = subprocess.run(
            [str(py), "-IBu", *map(str, args)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=False,
            timeout=45,
            cwd=parent,
            env=env,
        )
        validate(process.returncode == 0, process.stderr[-1000:])
        response = json.loads(process.stdout)
        validate(not response.get("error"), response.get("error"))
        return response

    def manager(op, **args):
        return call(python, [runtime / "lab/store.py", lab, op], args)

    manager("init")
    validate(records(lab) == old, "old Lab records were modified")
    print("Retained", {k: len(rows) for k, rows in old.items()})
    worker = resources / "channels/worker.py"
    # A matching index must not trigger an expensive rebuild.
    tick = call(sys.executable, [worker], {"version": 7, "op": "tick"})
    validate(tick["note"].startswith("已核对至"), tick)
    print("Index check", tick["note"])
    with subprocess.Popen(
        [str(python), "-IBu", str(worker), "--reader"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
        cwd=parent,
    ) as client:

        def ipc(op, **kwargs):
            start = time.monotonic()
            print(
                json.dumps({"version": 7, "op": op, **kwargs}),
                file=client.stdin,
                flush=True,
            )
            reply = json.loads(client.stdout.readline())
            validate(not reply.get("error"), reply.get("error"))
            print(
                op,
                kwargs.get("pool", ""),
                kwargs.get("filter", ""),
                round(1000 * (time.monotonic() - start)),
                "ms",
            )
            return reply

        data = ipc("info")
        validate(data["state"]["total"] == 0, "test feedback collision")
        for scope, pool in [("market", "market"), ("watch", "fixed")]:
            page = data["catalog"][pool]
            latest = page["days"][-1]
            lab_data = manager("channel_catalog", signalSource=scope)
            validate(lab_data["ready"], lab_data["note"])
            validate(
                len(page["days"]) == lab_data["days"]
                and page["rows"] == lab_data["rows"],
                scope,
            )
            validate(
                latest == lab_data["end"] and page["days"][0] == lab_data["start"],
                scope,
            )
            board = ipc("board", pool=pool, day=latest, filter="first")
            print(
                scope,
                lab_data["days"],
                lab_data["rows"],
                "latest",
                latest,
                board["totals"],
            )
            rows = ipc("board", pool=pool, day=latest, filter="daily")["rows"]
            validate(
                len(rows) == 10 and all(set(r) == {"symbol", "done"} for r in rows),
                pool,
            )
            card = ipc(
                "card", pool=pool, day=latest, symbol=rows[0]["symbol"], blind=True
            )
            validate(
                not any(
                    card.get(k) for k in ("future", "model", "personal", "outcome")
                ),
                "blind",
            )
            validate(card["bars"][-1]["date"] == latest, latest)
        validate(ipc("center")["state"]["total"] == 0, "accidental label")
        client.stdin.close()
        validate(client.wait(timeout=5) == 0, "reader shutdown")
    validate(records(lab) == old, "catalog affected legacy reports")
    print("Package and offline migration checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("app", "base", "pair", "backup"):
        parser.add_argument(name, type=lambda p: Path(p).resolve(strict=True))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(
        dir=HOST / ".tools", prefix="package-check-"
    ) as tmp:
        package(**vars(args), parent=Path(tmp))
