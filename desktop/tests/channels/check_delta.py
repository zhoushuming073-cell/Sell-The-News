"""Manual, bounded QA for daily refresh against the merged local pair.

Run with the desktop Research venv. No writes outside .tools/channels7/deltacheck.
Only the trading clock is shortened to play earlier closes. Never fabricate a
future bar, call a remote service, or run inference on the full archive.

    python -B tests/channels/check_delta.py
    python -B tests/channels/check_delta.py --pair .tools/channels7/release/pair --metadata-only
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / ".tools/channels7"
PAIR = STORE / "release/pair"
WORK = STORE / "deltacheck"
DATA = Path.home() / "Library/Application Support/com.sellthenews.desktop"
FILES = ("signals.sqlite", "market.sqlite")
TARGET = ("2026-12-30", "2026-12-31")
COLLISION = "2026-11-06"
START = "2026-12-23"
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[key] = "1"

from channels import desk, index, snapshots, worker


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def ignore(*_):
    pass


def stamp(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def read(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("pragma query_only=on")
    return db


def announce(note, data):
    print(note, json.dumps(data, ensure_ascii=False, default=str), flush=True)


@contextmanager
def clock_until(day):
    """Restrict the completed sessions while retaining the real underlying feed."""
    clock = index.exchange_days

    def limited(*args):
        return [d for d in clock(*args) if d <= day]

    with patch.object(index, "exchange_days", limited):
        yield


def day_values(db, d):
    return {
        r["symbol"]: dict(r)
        for r in db.execute("SELECT * FROM signals WHERE day=? ORDER BY symbol", (d,))
    }


def check_day(root, name, d):
    """Compare all model outputs and identities, allowing only floating point roundoff."""
    with closing(read(root / name)) as got, closing(read(PAIR / name)) as gold:
        a, b = day_values(got, d), day_values(gold, d)
        check(
            a.keys() == b.keys(),
            (name, d, "symbol difference", sorted(a.keys() ^ b.keys())[:12]),
        )
        check(bool(a), "No signals read")
        counters = {}
        errors = []
        beta_n = 0
        max_beta = max_error = 0.0
        for s, row in a.items():
            expected = b[s]
            check(row.keys() == expected.keys(), "schema mismatch")
            for k, v in row.items():
                other = expected[k]
                if k == "beta" and v is not None:
                    beta_n += 1
                if isinstance(v, float) and isinstance(other, float):
                    diff = abs(v - other)
                    max_error = max(max_error, diff)
                    if k == "beta":
                        max_beta = max(max_beta, diff)
                    if math.isclose(v, other, rel_tol=1e-12, abs_tol=1e-10):
                        continue
                if v != other:
                    counters[k] = counters.get(k, 0) + 1
                    if len(errors) < 8:
                        errors.append((s, k, str(v)[:70], str(other)[:70]))
        if counters:
            announce("differences", [name, d, counters, errors])
        stops = {}
        if name == "market.sqlite":
            for s, *_ in errors:
                statement = "select known,reason from discontinuities where symbol=? and known<=? order by known desc limit 2"
                stops[s] = {
                    "generated": [tuple(r) for r in got.execute(statement, (s, d))],
                    "reference": [tuple(r) for r in gold.execute(statement, (s, d))],
                }
        for table in (
            ("sessions", "collisions") if name == "market.sqlite" else ("sessions",)
        ):
            query = f"select * from {table} where day=? order by 1,2"
            matched = [tuple(r) for r in got.execute(query, (d,))]
            expected = [tuple(r) for r in gold.execute(query, (d,))]
            check(matched == expected, (d, table, matched[:2], expected[:2]))
        cohr = a["COHR"]
        check(cohr["n_bars"] == 60 and cohr["beta"] is not None, (d, "COHR history"))
        _, bars = desk.read_card(got, "COHR", d)
        _, legacy = desk.read_card(gold, "COHR", d)
        check(len(bars) == 66 and bars == legacy, (d, "COHR chart history"))
        totals = {
            k: sum(r[k] for r in a.values())
            for k in ("v18_first", "v19_first", "v18_signal", "v19_signal")
        }
        result = {
            "day": d,
            "file": name,
            "rows": len(a),
            "fields": len(cohr),
            **totals,
            "betas": beta_n,
            "differenceCounts": counters,
            "differences": errors,
            "discontinuities": stops,
            "maxBetaError": max_beta,
            "maxFloatError": max_error,
            "cohr": {
                k: cohr[k]
                for k in ("asset_id", "n_bars", "known", "beta", "close", "v0")
            },
            "cohrChart": len(bars),
            "isolated": len(matched) if name == "market.sqlite" else 0,
        }
        announce("compared" if counters else "matched", result)
        return result


def no_update(data, folder):
    before = {name: stamp(folder / name) for name in FILES}
    with (
        patch.object(
            snapshots, "build", side_effect=AssertionError("unexpected rebuild")
        ),
        patch.object(
            snapshots, "capture", side_effect=AssertionError("unexpected full scan")
        ),
    ):
        status = [worker.update(data, folder, ignore, force) for force in (False, True)]
    check(
        before == {name: stamp(folder / name) for name in FILES},
        "unchanged update wrote the database",
    )
    return status


def verify_delta(inputs):
    """Metadata-only branches. The extra clock sentinel is not a market-data fixture."""
    output = {}
    for name in FILES:
        meta = snapshots.metadata(PAIR / name)
        catalog = meta["lab_catalog"]
        first, last = catalog["start"], catalog["end"]
        market = meta["market"]

        planned = partial(
            snapshots.delta, previous=meta, market=market, first=first, last=last
        )

        same = planned(inputs)
        check(same is None, (name, "unchanged data would re-run", same))
        # Test scheduling only, without creating or evaluating a 2027 price.
        probe = "2027-01-04"
        future = {**inputs, "clock": [*inputs["clock"], probe]}
        projected = planned(future)
        check(projected == probe, (name, "fresh append", projected))
        # A newly available snapshot stamped on the previous close can
        # legitimately force replay of the final session on the next run.
        extra = {**future, "dated": {**inputs["dated"], last: "probe"}}
        overlap = planned(extra)
        check(overlap == (last if market else probe), (name, "dated prefix", overlap))
        # Distinguish a real correction from a file rewrite with identical bars.
        correction = "2026-12-24"
        field = "raw_bars" if market else "bars"
        changed = {**inputs, field: {**inputs[field], correction: "revised"}}
        check(planned(changed) == correction, (name, "revision ignored"))
        rewritten = {**inputs, "raw": "different publication"}
        check(planned(rewritten) is None, (name, "byte-only rewrite"))
        changed_code = {**inputs, "pipeline": "other code"}
        check(planned(changed_code) == first, (name, "model change ignored"))
        output[name] = {
            "unchanged": same,
            "appendSchedulerProbe": projected,
            "newEvidenceSchedulerProbe": overlap,
            "revisedBarSchedulerProbe": correction,
            "rows": catalog["rows"],
            "start": first,
            "end": last,
        }
    announce("merged metadata", output)
    return output


def record_capture(used):
    source_capture = snapshots.capture

    def observed(*args):
        current = source_capture(*args)
        used.append(current)
        return current

    return observed


def run(folder, *, metadata_only=False):
    source = index.source_path(DATA)
    data = folder / "app"
    root = data / "Reversal/v7"
    root.mkdir(parents=True)
    (data / "source").write_text(str(source))
    full = folder / "pair-clones"
    full.mkdir()
    report = {
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "days": [],
        "updates": [],
    }
    revision = index.revision(source)
    pipeline = snapshots.pipeline()
    before = {name: stamp(PAIR / name) for name in FILES}
    for name in FILES:
        meta = snapshots.metadata(PAIR / name)
        check(
            meta["source"] == str(source.resolve())
            and meta["inputRevision"] == revision,
            (name, "source publication differs from reference"),
        )
        check(meta["pipeline"] == pipeline, (name, "pipeline differs from reference"))
        snapshots.clone(PAIR / name, full / name)
        check(
            stamp(full / name)[0] != before[name][0],
            "fixture must not be hard-linked to reference",
        )
    report["mergedNoChange"] = no_update(data, full)
    announce("current pair", report["mergedNoChange"])
    if metadata_only:
        report["mergedDelta"] = verify_delta(snapshots.capture(source, ignore))
        check(
            index.revision(source) == revision and snapshots.pipeline() == pipeline,
            "source changed during QA",
        )
        check(
            before == {name: stamp(PAIR / name) for name in FILES},
            "reference files changed",
        )
        report.update(generated=[], revision=revision, pipeline=pipeline)
        return report
    # Keep actual market data reads and actual model calls bounded to short
    # test ranges, including through worker.update's internal dispatch.
    original = index.generate
    generated = []

    def generate(folder, dest, market, begin, end, progress):
        check(dest.resolve().is_relative_to(WORK.resolve()), "write outside fixture")
        check(
            ("2026-11-03" <= begin <= end <= COLLISION)
            or (START <= begin <= end <= TARGET[-1]),
            (begin, end, "refusing a long run"),
        )
        start = time.perf_counter()
        result = original(folder, dest, market, begin, end, progress)
        detail = {
            "market": market,
            "from": begin,
            "to": end,
            "rows": result[0],
            "seconds": round(time.perf_counter() - start, 2),
        }
        generated.append(detail)
        announce("generated", detail)
        return result

    with patch.object(index, "generate", generate):
        seed_until = "2026-12-29"
        with clock_until(seed_until):
            seed = snapshots.capture(source, ignore)
            check(seed["clock"][-1] == seed_until, "initial fixture clock mismatch")
            for name in FILES:
                snapshots.build(
                    folder / "absent",
                    root / name,
                    seed,
                    name == "market.sqlite",
                    START,
                    ignore,
                )
        del seed
        report["seed"] = seed_until
        for day in TARGET:
            # Capture is not replaced with cached or synthetic inputs.
            used = []

            old = {name: stamp(root / name) for name in FILES}
            count = len(generated)
            with (
                clock_until(day),
                patch.object(snapshots, "capture", record_capture(used)),
            ):
                status = worker.update(data, root, ignore, False)
                check(len(used) == 1, (day, "expected shared capture"))
                check(
                    len(generated) == count + 2, (day, "missing incremental generation")
                )
                check(
                    all(
                        call["from"] >= seed_until and call["to"] == day
                        for call in generated[count:]
                    ),
                    (day, "unexpectedly long replay"),
                )
                check(status.endswith(day), status)
                unchanged = no_update(data, root)
            archived = {stamp(path) for path in (root / "archive").glob("*.sqlite")}
            check(
                all(v in archived for v in old.values()),
                "previous version not recoverable",
            )
            check(not list(root.glob("pending-*")), "unfinished staged files")
            report["updates"].append(
                {"day": day, "status": status, "subsequent": unchanged}
            )
            for name in FILES:
                report["days"].append(check_day(root, name, day))
            if day == TARGET[-1]:
                report["mergedDelta"] = verify_delta(used[0])
            seed_until = day
            del used
        # The final two December sessions contain no ambiguous symbols. Use
        # a second real window where the control actually quarantined a pair.
        guard = folder / "guard"
        guard.mkdir()
        with clock_until(COLLISION):
            inputs = snapshots.capture(source, ignore)
            snapshots.build(
                folder / "absent",
                guard / "market.sqlite",
                inputs,
                True,
                "2026-11-03",
                ignore,
            )
        collision = check_day(guard, "market.sqlite", COLLISION)
        check(collision["isolated"] >= 2, "no collision tested")
        report["days"].append(collision)
    check(
        index.revision(source) == revision and snapshots.pipeline() == pipeline,
        "source changed during QA",
    )
    check(
        before == {name: stamp(PAIR / name) for name in FILES},
        "reference files changed",
    )
    report.update(generated=generated, revision=revision, pipeline=pipeline)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--pair",
        type=Path,
        default=PAIR,
        help="已合并的参考双库目录，默认 .tools/channels7/release/pair",
    )
    parser.add_argument(
        "--metadata-only",
        action="store_true",
        help="核验完整副本、交易日、来源和增量计划，跳过短窗口模型计算",
    )
    options = parser.parse_args()
    PAIR = options.pair.expanduser().resolve()
    if not all((PAIR / name).is_file() for name in FILES):
        parser.error(
            f"目录中需要已合并且已完成核验的 market.sqlite 与 signals.sqlite · {PAIR}"
        )
    WORK.mkdir(parents=True, exist_ok=True)
    check(not WORK.is_symlink(), "temporary root must not be a symlink")
    tempfile.tempdir = os.environ["TMPDIR"] = str(WORK)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(dir=WORK, prefix="run-") as tmp:
        summary = run(Path(tmp), metadata_only=options.metadata_only)
    summary.update(pair=str(PAIR), metadataOnly=options.metadata_only)
    summary["elapsed"] = round(time.perf_counter() - started, 2)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=WORK, prefix="qa-", suffix=".json", delete=False
    ) as log:
        json.dump(summary, log, ensure_ascii=False, indent=2)
    failures = [
        (d["day"], d["file"], d["differenceCounts"])
        for d in summary["days"]
        if d["differenceCounts"]
    ]
    announce(
        "DIFF" if failures else "OK",
        {"seconds": summary["elapsed"], "report": log.name},
    )
    check(not failures, failures)
