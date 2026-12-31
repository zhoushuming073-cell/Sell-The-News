"""Offline market inputs. All arrays use the same split basis and exchange calendar."""

import numpy as np
import pandas as pd

from daily import factor_names


class Market:
    def __init__(self, folder):
        f = pd.read_csv(
            folder / "daily.csv",
            float_precision="round_trip",
            dtype={"sym": str, "day": str},
        )
        if f.duplicated(["sym", "day"]).any() or f[["sym", "day"]].isna().any().any():
            raise ValueError("Invalid or duplicate daily keys")
        self.ds = sorted(f.day.unique())
        if (
            list(pd.to_datetime(self.ds, format="%Y-%m-%d").strftime("%Y-%m-%d"))
            != self.ds
            or len(self.ds) < 61
        ):
            raise ValueError("Expected at least 61 exchange dates as YYYY-MM-DD")
        self.names = (folder / "symbols.txt").read_text().split()
        if len(set(self.names)) != len(self.names) or not {"SPY", "QQQ"} <= set(
            self.names
        ):
            raise ValueError("Need unique symbols including QQQ and SPY")
        cols = ["o", "h", "l", "c", "v", "factor"]
        if "factor" not in f:
            f["factor"] = 1.0
        self.assets = {
            s: g.set_index("day")[cols].reindex(self.ds).astype(float)
            for s, g in f.groupby("sym")
        }
        for s in set(self.names + factor_names):
            a = self.assets[s]
            if s in factor_names and a.c.isna().any():
                raise ValueError("Missing factor " + s)
            b = a[a.c.notna()]
            if (
                not np.isfinite(b.values).all()
                or (b <= 0).any().any()
                or (b.h < b[["o", "c"]].max(axis=1)).any()
                or (b.l > b[["o", "c"]].min(axis=1)).any()
            ):
                raise ValueError("Invalid daily OHLCV for " + s)
        self.D = np.stack([self.assets[s].values for s in self.names])
        n, t = self.D.shape[:2]
        self.nb = np.load(folder / "lengths.npy", allow_pickle=False)
        if self.nb.shape != (t,) or not np.isin(self.nb, [42, 78]).all():
            raise ValueError("Expected 42 or 78 regular bars per session")
        self.nb = self.nb.astype(int)
        self.B = np.load(folder / "sip.npy", mmap_mode="r", allow_pickle=False)
        if self.B.shape != (n, t, 78, 6) or self.B.dtype.kind != "f":
            raise ValueError("Unexpected five-minute shape or dtype")
        for tape in self.B:
            mask = np.isfinite(tape[:, :, 0])
            if (
                np.any(mask & (np.arange(78) >= self.nb[:, None]))
                or not np.isnan(tape[~mask]).all()
            ):
                raise ValueError("Missing or off-session bars must be NaN")
            o, h, l, c, _v, _w = tape[mask].T
            if (
                not np.isfinite(tape[mask]).all()
                or np.any(tape[mask] <= 0)
                or np.any(h < np.maximum(o, c))
                or np.any(l > np.minimum(o, c))
            ):
                raise ValueError("Invalid 5m bar")


def pack(folder):
    """Convert two regular-session CSV files without interpolating missing bars."""
    symbols = (folder / "symbols.txt").read_text().split()
    days = sorted(pd.read_csv(folder / "daily.csv", usecols=["day"]).day.unique())
    calendar = pd.read_csv(folder / "sessions.csv").set_index("day").loc[days]
    lengths = calendar.bars.to_numpy()
    if len(calendar) != len(days) or not np.isin(lengths, [42, 78]).all():
        raise ValueError("Invalid session lengths")
    book = np.full((len(symbols), len(days), 78, 6), np.nan)
    for f in pd.read_csv(folder / "minutes.csv", chunksize=100000):
        i = pd.Index(symbols).get_indexer(f.sym)
        d = pd.Index(days).get_indexer(f.day)
        k = f.slot.to_numpy()
        if k.dtype.kind not in "iu" or np.any(
            (i < 0) | (d < 0) | (k < 0) | (k >= lengths[d])
        ):
            raise ValueError("Unknown symbol, day or slot")
        a = f[["o", "h", "l", "c", "v", "vwap"]].to_numpy(dtype=float)
        if (
            not np.isfinite(a).all()
            or f.duplicated(["sym", "day", "slot"]).any()
            or np.isfinite(book[i, d, k, 0]).any()
        ):
            raise ValueError("Missing or duplicate bar")
        book[i, d, k] = a
    np.save(folder / "lengths.npy", lengths)
    np.save(folder / "sip.npy", book)
