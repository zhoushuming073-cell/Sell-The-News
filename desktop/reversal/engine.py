"""Time-forward features. Each decision's j is the last visible native candle."""

from collections import deque
import math
import numpy as np, pandas as pd


def aggregate(v, width):
    a = v.assign(group=v.mm // width, native=v.index)
    out = (
        a.groupby(["d", "group"], sort=False)
        .agg(
            o=("o", "first"),
            h=("h", "max"),
            l=("l", "min"),
            c=("c", "last"),
            v=("v", "sum"),
            mm=("mm", "first"),
            j=("native", "last"),
            t=("t", "first"),
            end=("end", "last"),
            stamp=("stamp", "last"),
            factor=("factor", "last"),
            slot=("slot", "last"),
            size=("o", "size"),
        )
        .reset_index()
    )
    return out[out["size"] == width // 5].reset_index(drop=True)


class Observer:
    def __init__(self, S, A, ident):
        self.S = S
        self.a = A
        self.lo = S - 0.15 * A
        self.hi = S + 0.15 * A
        self.id = ident
        self.active = False
        self.failed = False
        self.low = math.inf
        self.n = 0
        self.stop = False
        self.turn = False
        self.age = 0

    def step(self, h, l, c, prev, highs):
        sig = []
        self.age += 1
        if self.failed:
            return sig
        if not self.active and prev > self.hi and l <= self.hi:
            if h < self.lo:
                self.failed = True
                return ["跳空穿越"]
            self.active = True
            sig.append("触带")
        if not self.active:
            return sig
        if c < self.lo:
            self.failed = True
            self.turn_was = self.turn
            self.stop_was = self.stop
            self.turn = self.stop = False
            return (
                sig
                + (["反转失败"] if self.turn_was else [])
                + (["撤销止跌"] if self.stop_was else [])
                + ["支撑失效"]
            )
        if l < self.low:
            if self.turn:
                sig.append("反转失败")
            if self.stop:
                sig.append("撤销止跌")
            self.low = l
            self.stop = self.turn = False
            self.n = 0
        else:
            self.n += 1
        if self.n >= 2 and c > self.S and not self.stop:
            self.stop = True
            sig.append("止跌")
        if (
            self.stop
            and not self.turn
            and c > self.hi
            and len(highs) >= 3
            and c > max(highs[-3:])
        ):
            self.turn = True
            sig.append("局部转涨")
        return sig


def zones(hist, A, px, minute):
    lows = hist.l.to_numpy()
    n = len(lows)
    weights = np.exp((np.arange(n) + 1 - n) / 20)
    pts = [(min(lows[-k:]), "滚动" + str(k)) for k in [5, 10, 20] if k <= n]
    for k in [2, 4]:
        for i in range(k, n - k):
            if lows[i] == min(lows[i - k : i + k + 1]):
                pts.append((lows[i], "摆动" + str(k)))
    if hist.h.iloc[-10:].max() - min(lows[-10:]) < 4 * A:
        pts.append((min(lows[-10:]), "箱底"))
    grid = np.linspace(min(lows) - A, max(hist.h) + A, 100)
    den = np.exp(-0.5 * ((grid[:, None] - lows) / (0.32 * A)) ** 2) @ weights
    vol = np.histogram(
        np.where(minute.w.notna(), minute.w, minute.c),
        bins=np.r_[
            grid + ((grid[0] - grid[1]) / 2), grid[-1] + (grid[1] - grid[0]) / 2
        ],
        weights=minute.v,
    )[0]
    for curve, name in [(den, "KDE"), (vol, "量价")]:
        peaks = (
            np.flatnonzero((curve[1:-1] > curve[:-2]) & (curve[1:-1] >= curve[2:])) + 1
        )
        for k in sorted(peaks, key=lambda i: -curve[i])[:4]:
            pts.append((grid[k], name))
    merged = []
    for level, kind in sorted(pts):
        if merged and level - merged[-1][0] < 0.3 * A:
            merged[-1][1].append(kind)
        else:
            merged.append((float(level), [kind]))

    def item(p, k):
        touch = np.abs(lows - p) <= 0.15 * A
        ix = np.flatnonzero(touch)
        done = ix[ix < n - 1]
        return dict(
            center=p,
            source="/".join(sorted(set(k))),
            tests=int(np.sum(touch & ~np.r_[False, touch[:-1]])),
            age=int(n - 1 - ix[-1]) if len(ix) else None,
            density=float(np.interp(p, grid, den)),
            rebound=float(np.mean((hist.h.to_numpy()[done + 1] - lows[done]) / A))
            if len(done)
            else None,
        )

    return [item(p, k) for p, k in merged]


def momentum(prices):
    x = np.arange(-11, 1, dtype=float)
    design = np.c_[x * 0 + 1, x, x * x / 2]
    w = np.exp(x / 5)
    inv = np.linalg.inv((design.T * w) @ design)
    proj = (inv @ design.T) * w
    r = np.full((len(prices), 3), np.nan)
    if len(prices) >= 12:
        y = np.lib.stride_tricks.sliding_window_view(np.log(prices), 12)
        b = y @ proj.T
        err = np.sqrt(((y - b @ design.T) ** 2 @ w) / 9 * inv[1, 1])
        scale = np.std(np.diff(y, axis=1), axis=1).clip(1e-6)
        r[11:] = np.c_[b[:, 1], b[:, 2], err] / scale[:, None]
    return r


def kalman(prices):
    level = np.log(prices[0])
    trend = 0.0
    p = q = 1.0
    c = 0.0
    out = []
    for y in np.log(prices):
        p, c, q = p + 2 * c + q + 0.05, c + q, q + 0.005
        err = y - level - trend
        level += trend + p / (p + 1) * err
        trend += c / (p + 1) * err
        p, c, q = p / (p + 1), c / (p + 1), q - c * c / (p + 1)
        out.append(trend)
    return out


def residual(a, refs):
    y = np.log(a.c).diff()
    x = []
    for ref in refs:
        z = (
            np.log(ref.set_index("stamp").c.reindex(a.stamp))
            .diff()
            .reset_index(drop=True)
        )
        x.append(z.to_numpy())
    out = np.full(len(y), np.nan)
    for j in range(60, len(y)):
        for size in range(len(x), 0, -1):
            predictors = np.column_stack(
                [np.ones(61)] + [v[j - 60 : j + 1] for v in x[:size]]
            )
            if np.isfinite(predictors).all():
                out[j] = (
                    y.iloc[j]
                    - predictors[-1]
                    @ np.linalg.lstsq(predictors[:-1], y.iloc[j - 60 : j], rcond=None)[
                        0
                    ]
                )
                break
    return pd.Series(out)


def decisions(m, s, v, day, breaks, refs=(), start_day=""):
    if not len(v):
        return []
    a = aggregate(v, 30)
    if a.empty:
        return []
    a["rv"] = a.v / a.groupby("mm").v.transform(
        lambda x: x.shift().rolling(20, min_periods=5).mean()
    ).replace(0, np.nan)
    a["vol"] = np.log(a.c).diff().rolling(13).std()
    a["dd"] = a.c / a.h.rolling(13).max() - 1
    a["dd5"] = a.c / a.h.rolling(65).max() - 1
    a["kf"] = kalman(a.c.to_numpy())
    a["speed"], a["accel"], a["se"] = momentum(a.c.to_numpy()).T
    a["market"] = (
        np.log(refs[0].set_index("stamp").c).diff().reindex(a.stamp).to_numpy()
        if refs
        else np.nan
    )
    res = residual(a, refs)
    a["res3"] = res.rolling(3).sum()
    a["res13"] = res.rolling(13).sum()
    a["z"] = (res - res.shift().rolling(60).mean()) / res.shift().rolling(
        60
    ).std().replace(0, np.nan)
    for width in [15, 60]:
        frame = aggregate(v, width)
        a["r" + str(width)] = (
            ((frame.c / frame.o - 1).set_axis(frame.stamp))
            .reindex(a.stamp, method="ffill")
            .to_numpy()
        )
    a["r5"] = (v.c / v.o - 1).reindex(a.j).to_numpy()
    a["dev"] = (v.c / v.w.replace(0, np.nan) - 1).reindex(a.j).to_numpy()
    dates = {d: i for i, d in enumerate(m.days)}
    rows = []
    episode = 0
    peak = 0
    fall = False
    adv = None
    cool = 0
    last_slot = -1
    for d, g in a.groupby("d", sort=False):
        if d < start_day:
            continue
        pos = dates[d]
        look = m.days[max(0, pos - 30) : pos]
        if (
            len(look) < 15
            or not set(look[-15:]) <= set(day.index)
            or set(look[-15:] + [d]) & breaks
        ):
            continue
        hist = day.reindex(look).dropna(subset=["o", "h", "l", "c"])
        if len(hist) < 15 or (hist.l <= 0).any() or (hist.h < hist.l).any():
            continue
        prev = float(hist.c.iloc[-1])
        S = float(hist.l.iloc[-5:].min())
        A = float(
            (np.maximum(hist.h, hist.c.shift()) - np.minimum(hist.l, hist.c.shift()))
            .iloc[-14:]
            .mean()
        )
        if not A > 0:
            continue
        start = int(g.j.iloc[0]) - 5
        candidates = zones(hist, A, prev, v.iloc[max(0, start - 390) : start])
        ob = Observer(S, A, s + ":" + d)
        highs = []
        approached = False
        for b in g.itertuples():
            if len(highs) * 30 != b.mm or b.v <= 0:
                break
            if last_slot != -1 and b.slot - last_slot != 6:
                adv = None
                fall = False
                peak = 0
            last_slot = b.slot
            if not fall:
                peak = max(peak, b.h)
            if not fall and peak - b.l >= 0.8 * A:
                episode += 1
                fall = True
                trough = b.l
            if fall:
                trough = min(trough, b.l)
            sig = ob.step(b.h, b.l, b.c, prev, highs)
            near = 0 <= (b.c - S) / A < 0.55
            if near and not approached and not ob.active and not ob.failed:
                sig.append("接近")
                approached = True
            state = "正常"
            if b.speed < -0.15:
                state = (
                    "加速下跌"
                    if b.accel < -0.1
                    else "减速"
                    if b.accel > 0.1
                    else "下跌"
                )
            if near:
                state = "接近支撑"
            if ob.active:
                state = "延续" if ob.turn else "止跌" if ob.stop else "止跌观察"
            if sig:
                state = sig[-1]
            if ob.failed:
                state = "支撑失效" if "反转失败" not in sig else "反转失败"
            below = [z for z in candidates if z["center"] <= b.c][-3:][::-1]
            above = [z for z in candidates if z["center"] > b.c]
            cool = max(0, cool - 1)
            extra = []
            if adv is None and not cool:
                targets = [
                    z["center"] for z in candidates if z["center"] + 0.15 * A < prev
                ]
                if targets:
                    adv = Observer(max(targets), A, s + ":" + b.stamp)
            frozen = None
            if adv:
                extra = adv.step(b.h, b.l, b.c, prev, highs)
                frozen = [adv.id, adv.S / b.factor, adv.a / b.factor]
                if adv.failed or adv.age >= 26 or (adv.active and b.c > adv.S + adv.a):
                    if adv.age >= 26:
                        extra.append("过期")
                    adv = None
                    cool = 2
            prior = max(highs[-3:]) if len(highs) >= 3 else None
            feat = {
                k: getattr(b, k)
                for k in (
                    "dd",
                    "dd5",
                    "vol",
                    "rv",
                    "speed",
                    "accel",
                    "se",
                    "kf",
                    "res3",
                    "res13",
                    "z",
                    "r5",
                    "r15",
                    "r60",
                    "dev",
                    "market",
                )
            }
            feat.update(
                closepos=(b.c - b.l) / max(b.h - b.l, 1e-8),
                gap=b.o / prev - 1,
                clock=b.mm / 390,
                highdist=(prior - b.c) / A if prior else None,
                atr=A / b.c,
                dist=(b.c - S) / A,
                hit=int(ob.active),
                hold=int(ob.stop),
                turn=int(ob.turn),
                fail=int(ob.failed),
                proxyMissing=int(not np.isfinite(b.res3)),
            )
            for key in ("KDE", "摆动", "滚动", "箱底", "量价"):
                feat[key] = min(
                    [
                        abs(z["center"] - b.c) / A
                        for z in candidates
                        if key in z["source"]
                    ],
                    default=None,
                )
            feat.update(
                density=below[0]["density"] if below else None,
                tests=below[0]["tests"] if below else None,
                rebound=below[0]["rebound"] if below else None,
            )
            feat = {
                k: round(float(x), 8) if x is not None and np.isfinite(x) else None
                for k, x in feat.items()
            }
            patterns = []
            if b.l < ob.lo and b.c > S:
                patterns.append("假破位收复")
            if ob.active:
                patterns.append("前低回踩")
            if "跳空穿越" in sig:
                patterns.append("跳空破位")
            if "反转失败" in sig:
                patterns.append("反弹后新低")
            if ob.turn and b.c - ob.low > A and ob.n <= 3:
                patterns.append("V 形")
            if b.speed < 0 and ob.failed:
                patterns.append("下跌中继")
            if any(
                "箱底" in z["source"] and b.l <= z["center"] + 0.15 * A < b.c
                for z in candidates
            ):
                patterns.append("箱底反弹")
            rows.append(
                dict(
                    symbol=s,
                    at=b.stamp,
                    j=b.j,
                    day=d,
                    episode=f"{s}:{episode}",
                    event=ob.id,
                    state=state,
                    signals=sig,
                    patterns=patterns or ["未分类"],
                    advanced=extra,
                    frozen=frozen,
                    features=feat,
                    S=S / b.factor,
                    A=A / b.factor,
                    bar_start=str(b.t)[:16],
                    available_at=b.stamp,
                    bar_end=b.stamp,
                    lo=ob.lo / b.factor,
                    hi=ob.hi / b.factor,
                    prior=prior / b.factor if prior else None,
                    close=b.c / b.factor,
                    volume=b.v * b.factor,
                    count=ob.n,
                    zones=[dict(z, center=z["center"] / b.factor) for z in below],
                    resistance=above[0]["center"] / b.factor if above else None,
                )
            )
            prev = b.c
            highs.append(b.h)
            if fall and b.c >= trough + 1.2 * A:
                fall = False
                peak = b.c
    return rows


class Paths:
    def __init__(self, m, v):
        self.v = v
        self.days = m.days
        self.number = {x: i for i, x in enumerate(m.days)}
        self.fin = {d: m.offset[d] + m.length[d] // 5 - 1 for d in self.days}
        for k in ["o", "h", "l", "c", "v", "slot", "d", "segment", "stamp", "factor"]:
            setattr(self, "volume" if k == "v" else k, v[k].to_numpy())
        self.start = v.t.dt.strftime("%Y-%m-%d %H:%M").to_numpy()

    def label(self, row, delay=0, up=0.05, down=0.03, optimistic=False):
        j = row["j"]
        i = j + 1 + delay
        if i >= len(self.slot):
            return {"status": "删失"}
        if (
            self.slot[i] - self.slot[j] != i - j
            or self.segment[i] != self.segment[j]
            or self.volume[i] <= 0
        ):
            return {"status": "不可成交"}
        p = self.o[i]
        hi = p * (1 + up)
        lo = p * (1 - down)
        day = self.number[self.d[i]]
        out = dict(entry_at=self.start[i], P0=p / self.factor[i], status="删失")
        stop = min(len(self.slot), i + 390)
        ix = np.arange(i, stop)
        limit = self.fin[self.days[min(day + 4, len(self.days) - 1)]]
        bad = np.flatnonzero(
            (self.slot[ix] != self.slot[i] + ix - i)
            | (self.segment[ix] != self.segment[j])
            | (self.slot[ix] > limit)
            | (self.volume[ix] <= 0)
        )
        if bad.size:
            stop = i + int(bad[0])
        if stop <= i:
            return {"status": "缺线"}
        high = self.h[i:stop]
        low = self.l[i:stop]
        hit = np.flatnonzero((high >= hi) | (low <= lo))
        end = stop - 1
        if len(hit):
            k = i + int(hit[0])
            o = self.o[k]
            both = lo < o < hi and self.h[k] >= hi and self.l[k] <= lo
            win = o >= hi or (o > lo and self.h[k] >= hi and (not both or optimistic))
            out.update(
                status="歧义" if both else "确定",
                y=int(not win),
                label_end=self.stamp[k],
                exit_at=self.stamp[k],
                gross=(o / p - 1) if o >= hi or o <= lo else up if win else -down,
            )
        elif day + 4 < len(self.days) and self.slot[end] == limit:
            out.update(
                status="确定",
                y=2,
                label_end=self.stamp[end],
                exit_at=self.stamp[end],
                gross=self.c[end] / p - 1,
            )
        elif stop < len(self.slot):
            out["status"] = "缺线"
        for n in [1, 3, 5]:
            if day + n > len(self.days):
                break
            k = i + self.fin[self.days[day + n - 1]] - self.slot[i]
            if k < stop:
                path = self.c[i : k + 1]
                out[str(n)] = {
                    "ret": path[-1] / p - 1,
                    "mfe": max(self.h[i : k + 1]) / p - 1,
                    "mae": min(self.l[i : k + 1]) / p - 1,
                    "draw": min(path / np.maximum.accumulate(np.r_[p, path])[1:] - 1),
                    "break": bool(min(path) < row["lo"] * self.factor[j]),
                    "end": self.stamp[k],
                }
        return out
