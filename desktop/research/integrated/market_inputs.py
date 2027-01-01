"""Read locally published prices in the current share unit with an explicit as-of boundary."""

import datetime as dt
import math

from common import NY, stamp


def bars(files, symbol, at):
    if not files.get("raw"):
        return [], ["请连接未复权日线行情，或由新版客户端传入已收盘价格。"]
    import duckdb

    warnings = []
    et = dt.datetime.fromisoformat(at).astimezone(NY)
    end = et.date() - dt.timedelta(days=int(et.hour < 16))
    with duckdb.connect(
        config={
            "threads": 2,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as db:
        db.execute("SET TimeZone='UTC'")
        if (
            files.get("master")
            and db.execute(
                "SELECT count(DISTINCT asset_id) FROM read_parquet(?) WHERE symbol=?",
                [files["master"], symbol],
            ).fetchone()[0]
            > 1
        ):
            return [], ["该代码涉及多个资产，请先按证券身份拆分。"]
        rows = db.execute(
            """
        SELECT DISTINCT ON(trade_date) trade_date,open,high,low,close,volume,ingested_at::TIMESTAMPTZ
        FROM read_parquet(?) WHERE symbol=? AND trade_date BETWEEN ? AND ?
          AND ingested_at::TIMESTAMPTZ<=?::TIMESTAMPTZ
          AND low>0 AND low<=least(open,close) AND high>=greatest(open,close)
          AND volume>=0 AND isfinite(open+high+low+close+volume)
        ORDER BY trade_date DESC, ingested_at DESC,open,high,low,close,volume LIMIT 320
        """,
            [files["raw"], symbol, end - dt.timedelta(days=550), end, at],
        ).fetchall()
        if not rows:
            return [], ["截至该时点没有已经入库的完整日线。"]
        splits = []
        if files.get("actions"):
            splits = db.execute(
                """
            WITH actions AS (
              SELECT DISTINCT ON(action_id) action_type,coalesce(try_cast(ex_date AS DATE),try_cast(effective_date AS DATE),try_cast(process_date AS DATE)) AS d,
                  old_rate,new_rate,ingested_at::TIMESTAMPTZ AS seen
              FROM read_parquet(?) WHERE symbol=? AND ingested_at::TIMESTAMPTZ<=?::TIMESTAMPTZ
              ORDER BY action_id,ingested_at DESC
            ) SELECT d,old_rate,new_rate,seen FROM actions WHERE d BETWEEN ? AND ?
              AND action_type IN ('forward_split','reverse_split')
            """,
                [files["actions"], symbol, at, rows[-1][0], et.date()],
            ).fetchall()
        else:
            warnings.append("缺公司行动表，未核验拆股。跨拆股价位不可比较。")
    result = []
    for day, opening, high, low, close, volume, seen in reversed(rows):
        scale = 1.0
        available = max(stamp(f"{day}T16:00"), stamp(seen.isoformat()))
        for ex, old, new, known in splits:
            if day < ex:
                if (
                    not old
                    or not new
                    or min(old, new) <= 0
                    or not math.isfinite(old / new)
                ):
                    return [], ["拆股比例无效，已停用价格。"]
                scale *= float(old / new)
                available = max(available, stamp(str(ex)), stamp(known.isoformat()))
        result.append(
            {
                "date": str(day),
                "available": available,
                "open": float(opening) * scale,
                "high": float(high) * scale,
                "low": float(low) * scale,
                "close": float(close) * scale,
                "volume": float(volume) / scale,
            }
        )
    if (et.date() - rows[0][0]).days > 5:
        warnings.append("最新收盘价已超过 5 个自然日，停止当日评分。")
    return result, warnings


def quote(files, symbol, at):
    rows, _ = bars(files, symbol, at)
    if not rows:
        return None
    r = rows[-1]
    if (
        dt.datetime.fromisoformat(at).astimezone(NY).date()
        - dt.date.fromisoformat(r["date"])
    ).days > 5:
        return None
    return {
        "price": r["close"],
        "available": r["available"],
        "source": f"本地收盘 {r['date']} · 按可用拆股记录换算",
    }
