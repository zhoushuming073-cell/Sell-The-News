"""Published partitions only. Calendar offsets count expected regular-session bars."""

import datetime as dt, hashlib, json, os, re, tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
import duckdb, numpy as np, pandas as pd

APP = Path.home() / "Library/Application Support/com.sellthenews.desktop"
ROOT = APP / "Reversal/v1"
HERE = Path(__file__).resolve().parent
NY = ZoneInfo("America/New_York")


def digest(s):
    return hashlib.sha256(s).hexdigest()


def write(p, obj):
    p.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile("w", dir=p.parent, delete=False) as t:
        json.dump(obj, t, ensure_ascii=False, allow_nan=False, default=str)
    os.replace(t.name, p)


def read(p, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def symbols(seq):
    if isinstance(seq, str):
        seq = re.split("[,， ]+", seq.strip().upper())
    return list(
        dict.fromkeys(
            x
            for x in seq
            if isinstance(x, str) and re.fullmatch("[A-Z0-9][A-Z0-9.-]{0,16}", x)
        )
    )


def watch():
    return symbols(read(APP / "settings.json", {}).get("watch", []))


def source():
    conf = Path(os.getenv("STN_RL_SOURCE_DIR", APP)) / "source"
    p = (
        Path(conf.read_text().strip())
        if conf.exists()
        else Path.home() / "QuantData/US_Equities"
    )
    for q in [p, p / "parquet", p / "US_Equities/parquet"]:
        if (q / "intraday_5m").is_dir():
            return q.resolve()
    raise ValueError("先在行情设置连接含 intraday_5m 的正式目录")


patterns = {
    "raw": "daily_bars_raw/year=*/data_*.parquet",
    "minutes": "intraday_5m/year=*/bucket=*/bars.parquet",
    "calendar": "calendar/us_trading_calendar.parquet",
    "actions": "corporate_actions/corporate_actions.parquet",
    "master": "security_master/current.parquet",
}


def listing(base):
    if any(base.glob(".tmp_*")):
        raise ValueError("行情正在发布，请稍后重试")
    files = {}
    meta = []
    for k, pat in patterns.items():
        files[k] = []
        for p in sorted(base.glob(pat)):
            if p.resolve() != p or not p.is_file() or re.search(r"[*?\[]", str(p)):
                raise ValueError("拒绝非正式分区")
            st = p.stat()
            meta.append([str(p), st.st_ino, st.st_size, st.st_mtime_ns])
            files[k].append(str(p))
        if not files[k] and k not in ("master", "actions"):
            raise ValueError("缺少 " + k)
    return files, digest(json.dumps(meta).encode())


class Market:
    def __init__(self):
        self.root = source()
        self.files, self.fp = listing(self.root)
        self.db = duckdb.connect(
            config={
                "memory_limit": "768MB",
                "threads": 2,
                "enable_external_access": True,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            }
        )
        cal = self.query(
            "select trade_date::varchar d,epoch(close_time::timestamp-open_time::timestamp)/60 len from read_parquet(?) order by 1",
            [self.files["calendar"]],
        )
        self.last = str(
            self.db.execute(
                "select max(trade_date) from read_parquet(?)", [self.files["minutes"]]
            ).fetchone()[0]
        )
        self.days = list(
            cal.d[cal.d <= min(self.last, dt.datetime.now(NY).date().isoformat())]
        )
        self.length = dict(zip(cal.d, cal.len.astype(int)))
        self.offset = dict(
            zip(cal.d, (cal.len // 5).cumsum().shift(1, fill_value=0).astype(int))
        )
        self.now = dt.datetime.now(NY).replace(tzinfo=None)

    def check(self):
        if source() != self.root or listing(self.root)[1] != self.fp:
            raise ValueError("分区中途变化，请重新扫描")

    def query(self, q, p):
        return self.db.execute(q, p).df()

    def parts(self, k, start, end):
        return [
            p
            for p in self.files[k]
            if start[:4] <= re.search("year=(....)", p)[1] <= end[:4]
        ]

    def pool(self):
        return symbols(
            [
                r[0]
                for r in self.db.execute(
                    "select distinct symbol from read_parquet(?) order by 1",
                    [self.files["minutes"]],
                ).fetchall()
            ]
        )

    def map_buckets(self, start, end):
        # Read two projected columns once before a broad scan. A ticker may change buckets.
        self.buckets = {}
        for s, b in self.db.execute(
            "select distinct symbol,bucket from read_parquet(?) where trade_date between ?::date and ?::date",
            [self.parts("minutes", start, end), start, end],
        ).fetchall():
            self.buckets.setdefault(s, set()).add(int(b))

    def load(self, names, start, end):
        params = [names, start, end]
        filt = " where symbol in (select unnest(?)) and trade_date between ?::date and ?::date "

        def part(k):
            files = self.parts(k, start, end)
            if k == "minutes" and hasattr(self, "buckets"):
                buckets = set().union(*(self.buckets.get(s, set()) for s in names))
                files = [
                    p
                    for p in files
                    if int(re.search("bucket=([0-9]+)", p)[1]) in buckets
                ] or files[:1]
            return [files, *params]

        if not self.parts("minutes", start, end):
            raise ValueError("所选期间无分区")
        m = self.query(
            """select symbol,trade_date::varchar d,ts_utc at time zone 'America/New_York' as t,session_minute::int mm,open o, high h,low l,close c,volume v,trade_count n,vwap w from read_parquet(?)"""
            + filt
            + " and session='regular' order by symbol,t",
            part("minutes"),
        )
        d = self.query(
            """select symbol,trade_date::varchar d,open o,high h,low l,close c,volume v,feed from read_parquet(?)"""
            + filt
            + " and adjustment='raw' qualify row_number() over(partition by symbol,trade_date order by ingested_at desc,feed,close)=1 order by symbol,trade_date",
            part("raw"),
        )
        actions = {}
        if self.files["actions"]:
            for s, date, a, old, new in self.db.execute(
                """select symbol,coalesce(ex_date,effective_date)::varchar,action_type,old_rate,new_rate from read_parquet(?) where symbol in (select unnest(?)) and action_type not in ('cash_dividend','rights_distribution') order by 2""",
                [self.files["actions"], names],
            ).fetchall():
                if date and start <= date <= end:
                    actions[s, date] = (
                        new / old
                        if a in ("forward_split", "reverse_split")
                        and old
                        and new
                        and new > 0
                        and old > 0
                        else 0
                    )
        m = m[m.t + pd.Timedelta(minutes=5) <= self.now].copy()
        m["slot"] = m.d.map(self.offset) + m.mm // 5
        valid = (
            (m.mm % 5 == 0)
            & (m.mm >= 0)
            & (m.mm < m.d.map(self.length))
            & (m.t == pd.to_datetime(m.d) + pd.to_timedelta(570 + m.mm, unit="m"))
        )
        valid &= (
            (m.l > 0)
            & (m.h >= m[["c", "o"]].max(axis=1))
            & (m.l <= m[["c", "o"]].min(axis=1))
            & (m.v >= 0)
            & np.isfinite(m[["o", "h", "l", "c", "v"]]).all(axis=1)
        )
        dup = m.duplicated(["symbol", "slot"], keep=False)
        tables = {}
        audit = []
        for s in names:
            g = m[m.symbol == s]
            v = g[valid.loc[g.index] & ~dup.loc[g.index]].copy().reset_index(drop=True)
            day = d[d.symbol == s].copy().set_index("d")
            ratios = pd.Series(
                {k[1]: a for k, a in actions.items() if k[0] == s}, dtype=float
            )
            dates = [x for x in self.days if start <= x <= end]
            mult = ratios.reindex(dates, fill_value=1.0).replace(0, 1).cumprod()
            breaks = set(ratios[ratios == 0].index)

            def adjust(df, idx):
                f = np.array(mult.reindex(idx))
                df["factor"] = f
                for col in ["o", "h", "l", "c", "w"]:
                    if col in df:
                        df[col] *= f
                df["v"] /= f

            adjust(v, v.d)
            adjust(day, day.index)
            invalid_day = (
                (day.l <= 0)
                | (day.l > day[["c", "o"]].min(axis=1))
                | (day.h < day[["c", "o"]].max(axis=1))
                | (day.v <= 0)
                | ~np.isfinite(day[["o", "h", "l", "c", "v"]]).all(axis=1)
            )
            day = day[~invalid_day]
            # Only the day's first regular bar can invalidate the whole day.
            # A later extreme move must not rewrite an earlier decision.
            gap = v.o / v.c.shift()
            breaks.update(v.loc[(v.mm == 0) & ((gap < 0.55) | (gap > 1.85)), "d"])
            if not self.files["actions"]:
                breaks.update(dates)
            v["segment"] = (
                np.searchsorted(sorted(breaks), v.d.to_numpy(), side="right")
                if breaks
                else 0
            )
            v["end"] = v.t + pd.Timedelta(minutes=5)
            v["stamp"] = v.end.dt.strftime("%Y-%m-%d %H:%M")
            tables[s] = (v, day, breaks)
            audit.append(
                dict(
                    symbol=s,
                    rows=len(v),
                    first=v.stamp.iloc[0] if len(v) else None,
                    last=v.stamp.iloc[-1] if len(v) else None,
                    duplicates=int(dup.loc[g.index].sum()),
                    invalid=int((~valid.loc[g.index]).sum()),
                    zero=int((v.v == 0).sum()),
                    missing=int(v.slot.max() - v.slot.min() + 1 - len(v))
                    if len(v)
                    else None,
                    feed=list(day.feed.unique()),
                    breaks=sorted(breaks),
                    splits=len(ratios[ratios > 0]),
                )
            )
        return tables, audit
