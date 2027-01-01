"""Materialise dated research partitions using only dated identity evidence and historical closes."""

import concurrent.futures
import sqlite3
import subprocess
import sys
from pathlib import Path

base = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(base))


def part(y):
    root = Path(sys.argv[2]).resolve()
    path = root / f"market-{y}.sqlite"
    if path.exists():
        with sqlite3.connect(path) as db:
            start, end = db.execute("select min(day),max(day) from sessions").fetchone()
            assert start.startswith(str(y)) and end.startswith(str(y))
        return
    tmp = path.with_suffix(".tmp")
    if tmp.exists():
        raise RuntimeError(f"检查未完成的历史分区 {tmp}")
    with (root / f"{y}.log").open("w") as log:
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "channels.index",
                sys.argv[1],
                str(tmp),
                f"{y}-01-01",
                f"{y}-12-31",
            ],
            cwd=base,
            check=True,
            stdout=log,
            stderr=log,
        )
    tmp.rename(path)
    print(y, "ready", flush=True)


def merge(root, dest):
    from channels import snapshots

    folder = Path(sys.argv[1])

    def progress(text, n, total):
        if total <= 12 or n % 100 == 0:
            print(text, n, total, flush=True)

    inputs = snapshots.capture(folder, progress)
    parts = [
        root / f"market-{y}.sqlite"
        for y in range(int(sys.argv[5]) if len(sys.argv) > 5 else 2016, 2027)
    ]
    assert all(p.is_file() for p in parts)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stats = snapshots.assemble(parts, dest, inputs, True, progress)
    print("market", stats, flush=True)
    fixed = dest.with_name("signals.sqlite")
    if not fixed.exists():
        print(
            "fixed",
            snapshots.assemble(
                [root.parent / "active/signals.sqlite"], fixed, inputs, False, progress
            ),
            flush=True,
        )


if __name__ == "__main__":
    root = Path(sys.argv[2]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if sys.argv[3] == "merge":
        merge(root, Path(sys.argv[4]))
    else:
        with concurrent.futures.ThreadPoolExecutor(int(sys.argv[3])) as workers:
            list(workers.map(part, [int(y) for y in sys.argv[4:]]))
