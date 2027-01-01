"""One-sided US business-cycle estimates. Inputs are ALFRED interval vintages.

The activity model is a supervised, two-state Markov filter, *not* the NBER
committee's procedure or a replication of a published proprietary index. The
separate term-spread probit predicts a particular month, not a cumulative event.
"""
from __future__ import annotations

import datetime as dt
import math
from functools import lru_cache

import numpy as np
from scipy.special import expit, ndtr

ACTIVITY = ("PAYEMS", "INDPRO", "CE16OV", "W875RX1", "CMRMTSPL")
BREADTH = ACTIVITY + ("PCEC96",)
CURVE = ("GS10", "GS3M")
TRAIN = ACTIVITY + CURVE + ("USREC",)
FIRST = 1967 * 12
ARCHIVE_START = "2005-01-01"
EMBARGO = 24
HORIZON = 12
FRESHNESS = {code: (100 if code == "CMRMTSPL" else 80) for code in ACTIVITY + CURVE}


def _fresh(cut, period, codes):
    """Only gate a new reading. Never erase older observations used for estimation."""
    age = (dt.date.fromisoformat(cut) - dt.date.fromisoformat(period)).days
    return age >= 0 and all(age <= FRESHNESS[code] for code in codes)


@lru_cache(maxsize=8192)
def month(date: str) -> int:
    return int(date[:4]) * 12 + int(date[5:7]) - 1


def iso(m: int) -> str:
    return f"{m // 12:04}-{m % 12 + 1:02}-01"


def month_end(m: int) -> str:
    return str(dt.date.fromisoformat(iso(m + 1)) - dt.timedelta(days=1))


# Only for cuts before ALFRED starts carrying USREC. The official chronology
# through the Nov 2001 trough was already public by July 2003. Do not infer the
# end of the next cycle until both its peak and trough have been announced.
# https://www.nber.org/research/business-cycle-dating/business-cycle-dating-committee-announcements
EARLY_EPISODES = (
    ("1969-12", "1970-11"), ("1973-11", "1975-03"),
    ("1980-01", "1980-07"), ("1981-07", "1982-11"),
    ("1990-07", "1991-03"), ("2001-03", "2001-11"),
)


def labels_for(cut: str, months: np.ndarray, observed: np.ndarray) -> np.ndarray:
    labels = np.where((observed == 0) | (observed == 1), observed, np.nan)
    if ARCHIVE_START <= cut < "2011-05-02" and not np.isfinite(labels).any():
        episodes = EARLY_EPISODES
        if cut >= "2010-09-20":
            episodes += (("2007-12", "2009-06"),)
        labels[months <= month(episodes[-1][1])] = 0
        for peak, trough in episodes:
            labels[(months > month(peak)) & (months <= month(trough))] = 1
    # Exclude the whole latest 24 months, even if USREC already reports zeros.
    labels[months >= month(cut) - EMBARGO] = np.nan
    return labels


class VintagePanel:
    """Columnar interval selection for many independent time-machine queries."""

    def __init__(self, archives):
        self.arrays = {}
        self.windows = {}
        # PCEC96 supports descriptive breadth only, never the fitted matrix.
        for code in dict.fromkeys((*TRAIN, *BREADTH)):
            data = archives.get(code) or {}
            rows = data.get("rows", ())
            if rows:
                self.windows[code] = (data.get("since", ARCHIVE_START), data.get("through", "9999-12-31"))
                self.arrays[code] = (
                    np.asarray([month(r[0]) for r in rows], dtype=int),
                    np.asarray([int(r[1].replace("-", "")) for r in rows], dtype=int),
                    np.asarray([int(r[2].replace("-", "")) for r in rows], dtype=int),
                    np.asarray([r[3] for r in rows], dtype=float),
                )

                # Production archives are sorted. Support unordered imports as
                # well, keeping a single shared column array per series.
                cols = self.arrays[code]
                if (cols[0][1:] < cols[0][:-1]).any():
                    order = np.argsort(cols[0], kind="stable")
                    self.arrays[code] = tuple(x[order] for x in cols)

    def breadth_points(self, cut, period):
        """Seven monthly levels for measurement, breadth and prior 3m pace.

        Slice by observation month first. Revisions, withdrawals and archive
        lifetimes are then checked against the origin, never the audit date.
        """
        result = {code: {} for code in BREADTH}
        asof = int(cut.replace("-", ""))
        current = month(period)
        first, stop = current - 6, min(current + 1, month(cut))
        for code in BREADTH:
            if code not in self.arrays:
                continue
            since, through = self.windows[code]
            if not since <= cut <= through:
                continue
            indices, starts, ends, levels = self.arrays[code]
            lo, hi = indices.searchsorted((first, stop))
            valid = ((starts[lo:hi] <= asof) & (asof <= ends[lo:hi])
                     & np.isfinite(levels[lo:hi]))
            for i in lo + np.flatnonzero(valid):
                stamp = str(int(starts[i]))
                vintage = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
                result[code][iso(int(indices[i]))] = (float(levels[i]), vintage)
        return result

    def matrix(self, cut):
        end = month(cut)
        months = np.arange(FIRST - 1, end)
        values = np.full((len(months), len(TRAIN)), np.nan)
        asof = int(cut.replace("-", ""))
        for j, code in enumerate(TRAIN):
            if code not in self.arrays:
                continue
            # An open-ended vintage only remains verifiable through the
            # last successful capture of this particular series.
            since, through = self.windows[code]
            if not since <= cut <= through:
                continue
            indices, starts, ends, levels = self.arrays[code]
            ok = (indices >= FIRST - 1) & (indices < end) & (starts <= asof) & (asof <= ends)
            values[indices[ok] - (FIRST - 1), j] = levels[ok]
        values[~np.isfinite(values)] = np.nan
        return months, values

    def estimate(self, cut):
        months, values = self.matrix(cut)
        if cut < ARCHIVE_START or len(months) < 2:
            return None, None, {}
        y = labels_for(cut, months, values[:, -1])
        levels = values[:, :len(ACTIVITY)]
        with np.errstate(invalid="ignore", divide="ignore"):
            x = 100 * np.diff(np.log(np.where(levels > 0, levels, np.nan)), axis=0)
        x[~np.isfinite(x)] = np.nan
        spread = values[:, -3] - values[:, -2]
        current = activity(months[1:], x, y[1:])
        leading = forecast(months, spread, y)
        if current and not _fresh(cut, current["period"], current["available"]):
            current = None
        if leading and not _fresh(cut, leading["period"], CURVE):
            leading = None
        return (
            current,
            leading,
            {iso(int(i)): int(v) for i, v in zip(months, y) if math.isfinite(v)},
        )


def _oas_covariance(cov, n):
    """Finite-p OAS, Chen et al. (2010), eqs. 22–23, applied to pooled residuals.

    Small panels have just three to five features, so retain both 2/p terms.
    Here n is the number of training months. The class means are estimated and
    observations are serially dependent, making the Gaussian rule approximate.
    """
    p = cov.shape[0]
    trace = float(np.trace(cov))
    trace_square = float(np.sum(cov * cov))  # tr(S²) for a symmetric S
    numerator = (1 - 2 / p) * trace_square + trace ** 2
    denominator = (n + 1 - 2 / p) * (trace_square - trace ** 2 / p)
    shrink = 1.0 if denominator <= 0 else min(1.0, numerator / denominator)
    return (1 - shrink) * cov + (shrink * trace / p) * np.eye(p)


def activity(months, x, y):
    """Fit only on completed labelled months, then filter forward to the ragged edge."""
    known = np.isfinite(y)
    valid = np.isfinite(x)
    counts = valid & known[:, None]
    eligible = (counts.sum(axis=0) >= 180) & ((counts & (y[:, None] == 1)).sum(axis=0) >= 12)
    columns = np.flatnonzero(eligible)
    if len(columns) < 3:
        return None
    used = [ACTIVITY[i] for i in columns]
    x = x[:, columns]
    full = known & np.all(np.isfinite(x), axis=1)
    if full.sum() < 180 or y[full].sum() < 12 or (y[full] == 0).sum() < 120:
        return None
    # Require an employment measure and an independent activity measure.
    job = np.array([c in ("PAYEMS", "CE16OV") for c in used])
    valid = np.isfinite(x)
    ready = (valid.sum(axis=1) >= 3) & valid[:, job].any(1) & valid[:, ~job].any(1)
    ix = np.flatnonzero(ready)
    if not len(ix) or months[-1] - months[ix[-1]] > 2:
        return None
    last = int(ix[-1])
    center = np.median(x[full], axis=0)
    scale = 1.4826 * np.median(abs(x[full] - center), axis=0)
    if (scale < 1e-8).any():
        return None
    # Winsorization bounds and the covariance are learned afresh at every cut.
    z = np.clip((x - center) / scale, -6, 6)
    means = np.stack([z[full & (y == s)].mean(0) for s in (0, 1)])
    residual = z[full] - means[y[full].astype(int)]
    cov = residual.T @ residual / len(residual)
    cov = _oas_covariance(cov, len(residual)) + 1e-8 * np.eye(len(used))

    # Transition rows have a symmetric half-count prior. Missing labels never
    # create an artificial transition across a gap.
    pairs = known[1:] & known[:-1] & (np.diff(months) == 1)
    if pairs.sum() < 120:
        return None
    trans = np.full((2, 2), 0.5)
    np.add.at(trans, (y[:-1][pairs].astype(int), y[1:][pairs].astype(int)), 1)
    enter, stay = trans[:, 1] / trans.sum(axis=1)
    stationary = enter / (1 + enter - stay)
    cache = {}

    def update(prior, row, mask):
        # Marginal joint likelihood. Missing releases remove dimensions from
        # both the observation and the covariance, never a zero imputation.
        if not mask.any():
            return prior
        key = mask.tobytes()
        if key not in cache:
            sub = cov[mask, :][:, mask]
            cache[key] = (means[:, mask], np.linalg.inv(sub))
        means_subset, precision = cache[key]
        delta = row[mask] - means_subset
        dist = ((delta @ precision) * delta).sum(axis=1)
        log_ratio = (dist[0] - dist[1]) * 0.5
        return float(expit(math.log(prior / (1 - prior)) + log_ratio))

    posterior = float(stationary)
    path = []
    for i in range(max(0, last - 119), last + 1):
        prior = float(enter + (stay - enter) * posterior)
        posterior = update(prior, z[i], valid[i])
        path.append(posterior if ready[i] else None)
    active = valid[last]
    sensitivity = {}
    for j in np.flatnonzero(active):
        subset = active.copy()
        subset[j] = False
        sensitivity[used[j]] = round(update(prior, z[last], subset), 7)
    prev = path[-2] if len(path) > 1 else None
    return dict(
        period=iso(int(months[last])),
        probability=round(posterior, 7),
        previous=None if prev is None else round(prev, 7),
        prior=round(prior, 7),
        available=list(sensitivity),
        trained=used,
        leaveOneOut=sensitivity,
        trainStart=iso(int(months[full][0])),
        trainEnd=iso(int(months[full][-1])),
        trainN=int(full.sum()),
        recessionN=int(y[full].sum()),
        base=round(float(y[full].mean()), 7),
        enter=round(float(enter), 7),
        stay=round(float(stay), 7),
    )


def forecast(months, spread, y):
    """Expanding-window probit for USREC(t+12) using matched monthly CMT yields."""
    known = np.flatnonzero(np.isfinite(spread))
    if not len(known) or months[-1] - months[known[-1]] > 2 or len(y) <= HORIZON:
        return None
    target = y[HORIZON:]
    eligible = np.isfinite(spread[:-HORIZON]) & np.isfinite(target)
    obs = spread[:-HORIZON][eligible]
    truth = target[eligible]
    if len(obs) < 180 or truth.sum() < 12 or (truth == 0).sum() < 100 or np.std(obs) < 1e-6:
        return None
    design = np.column_stack([np.ones(len(obs)), obs])
    beta = np.zeros(2)
    for _ in range(60):
        # Fisher scoring. Refuse separated or non-convergent fits.
        eta = design @ beta
        prob = np.clip(ndtr(eta), 1e-10, 1 - 1e-10)
        density = np.exp(-0.5 * eta ** 2) / math.sqrt(2 * math.pi)
        weight = density / (prob * (1 - prob))
        info = (design.T * (weight * density)) @ design
        if not np.isfinite(info).all() or np.linalg.cond(info) > 1e10:
            return None
        step = np.linalg.solve(info, design.T @ (weight * (truth - prob)))
        beta += step
        if np.max(abs(step)) < 1e-7:
            break
    else:
        return None
    last = known[-1]
    latest = np.array([1.0, spread[last]])
    prediction = float(latest @ beta)
    # Do not interpret naive iid standard errors as calibrated forecast bounds:
    # the monthly labels cluster heavily within a very small number of episodes.
    return dict(
        period=iso(int(months[last])),
        target=iso(int(months[last]) + HORIZON),
        spread=round(float(spread[last]), 4),
        probability=round(float(ndtr(prediction)), 7),
        base=round(float(truth.mean()), 7),
        beta=[round(float(v), 6) for v in beta],
        trainStart=iso(int(months[HORIZON:][eligible][0])),
        trainEnd=iso(int(months[HORIZON:][eligible][-1])),
        trainN=len(obs),
        recessionN=int(truth.sum()),
        extrapolated=bool(spread[last] < obs.min() or spread[last] > obs.max()),
    )


def origin(cut, current, leading):
    """Keep first-vintage predictions separate from their future evaluations."""
    row = dict(cut=cut)
    for key, item in (("cycle", current), ("curve", leading)):
        if item:
            row[key] = dict(period=item["period"], target=item.get("target", item["period"]),
                            p=item["probability"], base=item["base"])
            if key == "cycle":
                row[key]["n"] = len(item["available"])
    return row


def _mature_origins(path, truth, key):
    # Sort so a repeated target is counted once, at its *first* eligible origin.
    unique = {}
    for row in sorted(path, key=lambda x: x["cut"]):
        item = row.get(key)
        if item and truth.get(item["target"]) in (0, 1):
            unique.setdefault(item["target"], item)
    return unique


def evaluate_confirmation(path, truth):
    """Separate abstention from a confirmed but wrong direction.

    The confirmation gate can accept or abstain, never invert the model.
    In particular a later decision cannot replace a first-origin abstention.
    """
    rows = _mature_origins(path, truth, "cycle")
    if not rows or any("confirmed" not in item for item in rows.values()):
        return None
    confirmed = hit = missed = skipped = false_alarms = 0
    for target, item in rows.items():
        recession = truth[target] == 1
        if not item["confirmed"]:
            skipped += int(recession)
            continue
        confirmed += 1
        contraction = item["p"] >= 0.5
        if recession:
            hit += int(contraction)
            missed += int(not contraction)
        elif contraction:
            false_alarms += 1
    return dict(n=len(rows), confirmed=confirmed, abstained=len(rows)-confirmed,
                recessionN=hit+missed+skipped, hit=hit, missed=missed,
                skipped=skipped, falseAlarms=false_alarms)


def evaluate_path(path, truth, key):
    unique = _mature_origins(path, truth, key)
    if not unique:
        return None
    dates = sorted(unique)
    actual = np.array([truth[d] for d in dates])
    probability = np.array([unique[d]["p"] for d in dates])
    base = np.array([unique[d]["base"] for d in dates])
    positive = probability[actual == 1]
    negative = probability[actual == 0]
    auc = None
    if len(positive) and len(negative):
        delta = positive[:, None] - negative
        auc = round(float(np.mean((delta > 0) + 0.5 * (delta == 0))), 4)
    # A failed model origin in the middle of a recession is a coverage gap,
    # not a new episode. Count each official run with at least one tested month.
    starts = set()
    for date in dates:
        if truth[date] == 1:
            m = month(date)
            while truth.get(iso(m - 1)) == 1:
                m -= 1
            starts.add(m)
    return dict(
        n=len(dates), first=dates[0], last=dates[-1],
        recessionN=int(actual.sum()), episodes=len(starts),
        brier=round(float(np.mean((probability - actual) ** 2)), 5),
        baseline=round(float(np.mean((base - actual) ** 2)), 5),
        auc=auc,
        missed=int((positive < 0.5).sum()),
        falseAlarms=int((negative >= 0.5).sum()),
    )


def walk(panel, cut, truth, history=None, *, confirm=None):
    """Replay ET month-ends only. Never derive an old point from today's path."""
    first, stop = month(ARCHIVE_START), month(cut)
    if cut == month_end(stop):
        stop += 1
    result = []
    previous = {row["cut"]: row for row in history or () if row.get("cut", "") < cut}
    for m in range(first, stop):
        date = month_end(m)
        # Compact history lacks prior, sensitivity and the other inputs to
        # describe(). Recompute when the caller requests a confirmation audit.
        if date in previous and confirm is None:
            row = previous[date]
        else:
            a, b, _ = panel.estimate(date)
            row = origin(date, a, b)
            if a and confirm is not None:
                points = panel.breadth_points(date, a["period"])
                label, accepted = confirm(date, a, points)
                row["cycle"].update(label=label, confirmed=bool(accepted))
        # Shading belongs to the *calendar month* of this origin, not to
        # either target. Never reuse an ex-post label from a later replay.
        result.append(dict(row, truth=truth.get(iso(m))))
    return dict(
        history=result,
        activity=evaluate_path(result, truth, "cycle"),
        forecast=evaluate_path(result, truth, "curve"),
        confirmation=evaluate_confirmation(result, truth) if confirm is not None else None,
        embargo=EMBARGO,
    )
