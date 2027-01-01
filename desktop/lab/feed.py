"""Read only published partitions. No catalogue attachment, extensions, or generated prices."""

from identity import version
from collections import defaultdict
from itertools import groupby
from pathlib import Path
import hashlib
import json
import _duckdb as sql
from settings import Bar


class Feed:
    def __init__(self, files, cfg, asof=False):
        self.cfg = cfg
        self.asof = asof
        self.files = files
        self.paths = [p for group in files.values() for p in group]
        self.fingerprint = version(self.paths)
        self.db = sql.connect(
            ":memory:",
            config={
                "threads": 4,
                "memory_limit": "3GB",
                "temp_directory": "",
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            },
        )
        self.bench = list(dict.fromkeys([cfg["benchmark"], "SPY", "QQQ"]))
        self.names = sorted(set(cfg["symbols"] + self.bench))
        self.bounds = [cfg["start"], cfg["end"]]
        self.warnings = {
            "股票池依据当日日K，缺少历史成分与完整退市映射，存在幸存者和代码复用风险"
        }
        if cfg["mode"] != "raw":
            self.warnings.add("供应商复权序列可能使用之后的公司行动，不保证时点一致")
        if not files.get(cfg["mode"]):
            raise ValueError("当前行情源缺少该复权口径")
        if not files.get("calendar"):
            raise ValueError("缺少交易日历，拒绝按行号推断下一交易日")
        self.calendar = [
            r[0]
            for r in self.db.execute(
                """SELECT DISTINCT trade_date::VARCHAR AS d
            FROM read_parquet(?) WHERE trade_date::DATE BETWEEN ?::DATE AND ?::DATE ORDER BY d""",
                [files["calendar"], *self.bounds],
            ).fetchall()
        ]
        if not self.calendar:
            raise ValueError("所选区间没有交易日")
        from datetime import date

        if (
            date.fromisoformat(self.calendar[0]) - date.fromisoformat(cfg["start"])
        ).days > 5 or (
            date.fromisoformat(cfg["end"]) - date.fromisoformat(self.calendar[-1])
        ).days > 5:
            raise ValueError("交易日历未覆盖所选区间，请调整起止日期")
        self.audit = dict(duplicates=0, invalid=0, missing=0)
        pool_descriptor = {
            "symbols": sorted(set(cfg["symbols"])),
            "benchmark": cfg["benchmark"],
            "market": cfg["market"],
            "start": cfg["start"],
            "end": cfg["end"],
        }
        self.audit.update(
            stockPoolSize=len(pool_descriptor["symbols"]),
            stockPoolDigest=hashlib.sha256(
                json.dumps(pool_descriptor, ensure_ascii=False, sort_keys=True).encode()
            ).hexdigest(),
            benchmark=cfg["benchmark"],
            calendarStart=self.calendar[0],
            calendarEnd=self.calendar[-1],
        )
        self.actions = defaultdict(list)
        self.links = {}
        self.read_actions()
        if files.get("master"):
            pool = "" if cfg["market"] else "WHERE symbol IN (SELECT unnest(?))"
            args = [] if cfg["market"] else [self.names]
            n = self.db.execute(
                f"""SELECT count(*) FROM (SELECT symbol FROM read_parquet(?) {pool}
                GROUP BY symbol HAVING count(DISTINCT asset_id)>1)""",
                [files["master"], *args],
            ).fetchone()[0]
            self.audit["reused"] = n
            if n:
                self.warnings.add(
                    f"所查代码中有 {n} 个对应多个历史资产 ID，未做身份拼接"
                )
        self.audit["sessions"] = len(self.calendar)

    def read_actions(self):
        cfg = self.cfg
        if not self.files.get("actions"):
            if cfg["mode"] != "all":
                raise ValueError("原始或拆股口径需要公司行动表")
            self.warnings.add("缺少公司行动表，无法核验退市和更名")
            return
        if self.asof:
            from timed_actions import read_timed_actions

            read_timed_actions(self)
            return
        pool = "" if cfg["market"] else "AND symbol IN (SELECT unnest(?))"
        args = [] if cfg["market"] else [self.names]
        rows = self.db.execute(
            f"""SELECT coalesce(ex_date,effective_date,process_date)::VARCHAR AS d,
            symbol,action_type,rate,new_rate,old_rate,payable_date,action_id,ingested_at FROM read_parquet(?)
            WHERE coalesce(ex_date,effective_date,process_date) BETWEEN ? AND ? {pool}
            ORDER BY action_id NULLS LAST,ingested_at DESC NULLS LAST,
            d,symbol,action_type,rate,new_rate,old_rate,payable_date""",
            [self.files["actions"], *self.bounds, *args],
        ).fetchall()
        # A null action_id used to collapse every anonymous action into one
        # DISTINCT ON group. Preserve all events while still selecting the
        # newest revision for a stable identifier.
        unique = []
        seen = set()
        for row in rows:
            d, s, k, rate, new, old, payable, action_id, _ingested = row
            key = (
                ("id", action_id)
                if action_id is not None
                else ("event", d, s, k, rate, new, old, payable)
            )
            if key in seen:
                continue
            seen.add(key)
            unique.append((d, s, k, rate, new, old, payable))
        rows = unique
        self.audit["actions"] = len(rows)
        split_mode = cfg["mode"] == "split"
        ratios = {}
        if split_mode:
            if not self.files.get("raw"):
                raise ValueError("拆股口径需要原价换算每股分红")
            # Existing split series is in vendor share units. A cash dividend
            # belongs to yesterday's shares, so use yesterday's conversion only.
            query = f"""WITH cal AS (
                  SELECT d,lag(d) over(order by d) prev FROM
                  (SELECT DISTINCT trade_date::DATE d FROM read_parquet(?))
                ), dividends AS (
                  SELECT DISTINCT symbol,ex_date,prev FROM read_parquet(?) JOIN cal ON ex_date::DATE=d
                  WHERE action_type='cash_dividend' AND ex_date BETWEEN ? AND ? {pool})
                SELECT d.symbol,d.ex_date,r.volume::DOUBLE/s.volume,r.close,s.close
                FROM dividends d JOIN read_parquet(?) s ON s.symbol=d.symbol AND s.trade_date=d.prev
                JOIN read_parquet(?) r ON r.symbol=d.symbol AND r.trade_date=d.prev
                WHERE r.volume>0 AND s.volume>0 AND r.close>0 AND s.close>0
                QUALIFY count(*) OVER(PARTITION BY d.symbol,d.ex_date)=1"""
            values = self.db.execute(
                query,
                [
                    self.files["calendar"],
                    self.files["actions"],
                    *self.bounds,
                    *args,
                    self.files["split"],
                    self.files["raw"],
                ],
            ).fetchall()
            ratios = {
                (s, d): ratio
                for s, d, ratio, raw, adjusted in values
                if abs(raw * ratio - adjusted) <= max(0.011, adjusted * 0.0001)
            }
        sessions = set(self.calendar)
        splits = {
            (d, s) for d, s, k, *_ in rows if k in ("forward_split", "reverse_split")
        }
        for d, s, k, rate, new, old, payable in rows:
            if k in ("forward_split", "reverse_split"):
                if cfg["mode"] != "raw":
                    continue
                if not old or not new or old < 0 or new < 0:
                    raise ValueError(f"{s} {d} 拆股比例无效")
                action = (s, "split", new / old)
            elif k == "cash_dividend":
                if cfg["mode"] == "all":
                    continue
                if d == self.calendar[0]:
                    # All accounts start flat, and benchmark starts at first close.
                    continue
                if (d, s) in splits:
                    self.warnings.add(
                        "同日除息与拆股按拆股前持股计息，需核对公告的每股单位"
                    )
                if rate is None or (split_mode and (s, d) not in ratios):
                    if s in self.bench:
                        raise ValueError(f"{s} {d} 基准股息缺少可靠换算依据")
                    action = (s, "unpriced", 0.0)
                    self.warnings.add(
                        "部分股息缺少前日换算依据，若持仓涉及该事件则中止"
                    )
                else:
                    action = (s, "dividend", rate * ratios.get((s, d), 1), payable)
            else:
                action = (s, k, 0.0)
                self.audit[k] = self.audit.get(k, 0) + 1
            if d not in sessions:
                self.warnings.add("部分公司行动日期未匹配交易日，需复核")
            self.actions[d].append(action)

    def rows(self):
        cfg = self.cfg
        pool = "" if cfg["market"] else "AND symbol IN (SELECT unnest(?))"
        args = [] if cfg["market"] else [self.names]
        for year, group in groupby(self.calendar, key=lambda d: d[:4]):
            dates = list(group)
            parts = [
                p for p in self.files[cfg["mode"]] if "year=" + year in Path(p).parts
            ]
            if not parts:
                raise ValueError(f"{year} 年行情分区缺失")
            cur = self.db.execute(
                f"""SELECT trade_date::VARCHAR,symbol,open,high,low,close,volume,adjustment
               FROM read_parquet(?) WHERE trade_date BETWEEN ?::DATE AND ?::DATE {pool}
               ORDER BY trade_date,symbol,ingested_at DESC NULLS LAST,feed,open,high,low,close,volume""",
                [parts, dates[0], dates[-1], *args],
            )
            while batch := cur.fetchmany(16384):
                yield from batch

    def __iter__(self):
        from math import isfinite

        cfg = self.cfg
        excluded = set()
        previous = {}
        benchmark_owners = {}
        index = {}
        seen = set()
        rows = iter(self.rows())
        row = next(rows, None)
        allowed = set(cfg["symbols"])
        for day in self.calendar:
            bars = {}
            while row and row[0] <= day:
                d, s, o, h, l, c, v, mode = row
                row = next(rows, None)
                if mode != cfg["mode"]:
                    raise ValueError("分区口径不符")
                if (
                    d != day
                    or not s
                    or not all(x is not None and isfinite(x) for x in (o, h, l, c, v))
                    or not (v >= 0 and 0 < l <= min(o, c) <= max(o, c) <= h)
                ):
                    self.audit["invalid"] += 1
                    continue
                if s in bars:
                    self.audit["duplicates"] += 1
                    continue
                # DuckDB can return Decimal for a fixed-point parquet column.
                # Match Bar's float contract before applying split/dividend factors.
                bars[s] = Bar(float(o), float(h), float(l), float(c), v)
            if not bars:
                raise ValueError(f"{day} 全部行情缺失")
            if self.asof:
                from quote_links import route

                self.actions[day] = route(self, day, bars, self.actions[day])
                for _, kind, *_ in self.actions[day]:
                    if kind in ("unverified_rename", "rename_conflict"):
                        self.audit["blockedActions"] += 1
            adjustments = defaultdict(lambda: [1.0, 0.0])
            late = defaultdict(float)
            for s, k, r, *more in self.actions[day]:
                if k == "split":
                    adjustments[s][0] *= r
                if k == "dividend":
                    adjustments[s][1] += r
                if k == "late_dividend" and s in self.bench:
                    late[s] += benchmark_owners.get((s, more[1]), 0) * r
            for s in self.bench:
                if s in excluded:
                    index.pop(s, None)
                    if (
                        not getattr(self, "export", False)
                        and not cfg["market"]
                        and s not in allowed
                    ):
                        bars.pop(s, None)
                    continue
                if s not in bars:
                    if s == cfg["benchmark"]:
                        raise ValueError(f"基准 {s} 在 {day} 缺失，请修改基准或区间")
                    self.warnings.add(s + " 对照行情不全，缺失日起不再延用")
                    excluded.add(s)
                    index.pop(s, None)
                    continue
                px = bars[s].close
                split, div = adjustments[s]
                if self.asof and s in previous:
                    benchmark_owners[s, day] = index[s] / previous[s]
                index[s] = (
                    index[s] * (px * split + div) / previous[s] + late[s]
                    if s in previous
                    else cfg["capital"]
                )
                previous[s] = px
                if (
                    not getattr(self, "export", False)
                    and not cfg["market"]
                    and s not in allowed
                ):
                    del bars[s]
            if not cfg["market"]:
                self.audit["missing"] += len(allowed - set(bars))
            seen.update(bars)
            yield day, bars, self.actions[day], index.copy()
        if not seen:
            raise ValueError("股票池没有有效行情")
        if not cfg["market"] and allowed - seen:
            raise ValueError("无行情代码 " + ",".join(sorted(allowed - seen)))
        if self.audit["missing"]:
            self.warnings.add("指定池存在缺行情交易日，未填造价格")
        if self.audit["invalid"] or self.audit["duplicates"]:
            self.warnings.add("已过滤异常行情并按入库时间去重")
        if self.fingerprint != version(self.paths):
            raise ValueError("回测期间数据版本发生变化，请刷新后重跑")
