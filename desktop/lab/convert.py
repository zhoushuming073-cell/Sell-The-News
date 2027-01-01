"""Build US equity LEAN files from the same validated daily stream used by the UI."""

from collections import defaultdict
from decimal import Decimal, localcontext
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import re
import zlib
from identity import version

NAME = re.compile(r"[A-Z0-9][A-Z0-9.\- ]{0,39}")


def factors(events):
    pf = sf = Decimal(1)
    lines = ["20501231,1,1,0"]
    with localcontext() as ctx:
        ctx.prec = 35
        for d, price, dividend, ratio in reversed(events):
            pf *= 1 - Decimal(str(dividend)) / Decimal(str(price))
            sf /= Decimal(str(ratio))
            if min(sf, pf) < Decimal("1e-22") or max(sf, pf) > Decimal("1e22"):
                raise ValueError("拆股或股息因子超出 LEAN 可用精度")
            lines.append(f"{d},{pf:.26f},{sf:.26f},{price:.4f}")
        lines.append(f"19900101,{pf:.26f},{sf:.26f},0")
    return "\n".join(reversed(lines)) + "\n"


def convert(feed, send):
    root = Path("Data/equity/usa")
    for name in ("daily", "map_files", "factor_files"):
        (root / name).mkdir(parents=True)
    # Compress completed chunks instead of retaining every OHLCV object for a decade.
    buffers, chunks, last = defaultdict(bytearray), defaultdict(list), {}
    events, bad = defaultdict(list), {}
    # A later unpriced event must not remove past bars (or pre-emptively
    # remove an issuer from a strategy). Only a holding crossing an unvalued
    # event makes a protected raw-price run invalid.
    protected = feed.cfg.get("dayProtection", False)
    deferred = defaultdict(dict)
    stale_splits = 0

    def unreliable(s, day, reason):
        if protected:
            deferred[day][s] = reason
        else:
            bad[s] = day + " " + reason

    total = len(feed.calendar)
    missing = set()
    for i, (day, bars, actions, _) in enumerate(feed):
        if i % 25 == 0:
            send(
                progress=0.01 + 0.12 * i / total,
                date=day,
                detail=f"转换日线 {i + 1}/{total}",
            )
        merged = defaultdict(lambda: [0.0, 1.0])
        for s, k, v, *_ in actions:
            if k == "dividend":
                merged[s][0] += v
            if k == "split":
                merged[s][1] *= v
            if k == "unpriced":
                unreliable(s, day, "股息无法换算")
        for s, (div, split) in merged.items():
            if s in last:
                d, price = last[s]
                previous = feed.calendar[i - 1].replace("-", "")
                if price <= div or div and d != previous:
                    unreliable(s, day, "缺少有效公司行动前收盘")
                    div = 0
                if split != 1 and d != previous:
                    # A pure split ratio is independent of the last price.
                    # Stamp the actual effective date, never the last trade.
                    stale_splits += 1
                if div or split != 1:
                    events[s].append((previous, price, div, split))
        key = day.replace("-", "")
        date = key + " 00:00,"
        for s, b in bars.items():
            if not NAME.fullmatch(s) or not b.volume:
                missing.add(s)
                continue
            close = round(b.close * 10000)
            if min(close, round(b.low * 10000)) <= 0:
                unreliable(s, day, "价格低于 LEAN 精度")
                continue
            buf = buffers[s]
            buf.extend(
                (
                    date
                    + "%d,%d,%d,%d,%d\n"
                    % (
                        round(b.open * 10000),
                        round(b.high * 10000),
                        round(b.low * 10000),
                        close,
                        b.volume,
                    )
                ).encode()
            )
            last[s] = (key, close / 10000)
            if len(buf) > 32768:
                chunks[s].append(zlib.compress(buf, 1))
                buf.clear()
    if feed.fingerprint != version(feed.paths):
        raise ValueError("转换时行情已变化")
    count = 0
    for s, buf in buffers.items():
        if s in bad:
            continue
        stem = s.lower()
        try:
            lines = factors(events[s])
        except ValueError as ex:
            bad[s] = str(ex)
            continue
        if count % 1000 == 0:
            send(
                progress=0.13 + 0.05 * count / len(buffers),
                date="",
                detail=f"打包证券 {count}/{len(buffers)}",
            )
        (root / "map_files" / (stem + ".csv")).write_text(
            f"19900101,{stem},Q\n20501231,{stem},Q\n"
        )
        (root / "factor_files" / (stem + ".csv")).write_text(lines)
        with ZipFile(
            root / "daily" / (stem + ".zip"), "w", ZIP_DEFLATED, compresslevel=1
        ) as z:
            z.writestr(
                stem + ".csv",
                b"".join(zlib.decompress(c) for c in chunks.pop(s, [])) + buf,
            )
        count += 1
    required = (
        {feed.cfg["benchmark"]}
        if feed.cfg["market"]
        else set(feed.cfg["symbols"] + [feed.cfg["benchmark"]])
    )
    for s in sorted(required):
        if s not in buffers or s in bad:
            raise ValueError(s + " " + bad.get(s, "没有可用的 LEAN 日线"))
    import json

    Path("audit.json").write_text(
        json.dumps(
            dict(
                skipped=bad,
                symbols=count,
                zeroOrUnsupported=len(missing),
                deferred=deferred,
                staleSplits=stale_splits,
            )
        )
    )
