"""Walk-forward calibrated probability models (Hierarchical EB & L2 Logistic + OOF Platt).

Strict anti-leakage guarantees:
- Only consumes MatureEventRecord instances whose H-day horizon finished on or before `as_of_date`.
- Layer-2 Platt calibration trains strictly on chronological out-of-fold Layer-1 logits.
- Outputs three distinct verifiable heads without assuming independence or summing them:
    1. p_fail (box invalidation probability over H days)
    2. (p_win, p_loss, p_to) mutually exclusive triple-barrier probabilities summing to 1
    3. p_tail & es_tail (extreme loss probability and conditional tail severity)
- Preserves uncertainty estimates, effective clustered sample size, and conservative cold-start degradation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple
import math

import numpy as np

try:
    from config import StrategyConfig
    from factors import FactorSnapshot
    from state_machine import WarningAssessment
except ImportError:  # pragma: no cover
    from .config import StrategyConfig
    from .factors import FactorSnapshot
    from .state_machine import WarningAssessment


FEATURE_NAMES: Tuple[str, ...] = (
    "f1_lower_drift",
    "f1_mid_drift",
    "f1_width_change",
    "f2_amp_slope",
    "f2_ttm_slope",
    "f3_sker_short",
    "f3_sker_long",
    "f4_eb_rate",
    "f4_n_hist_log",
    "f5_recovery_strength",
    "f5_unrecovered",
    "f6_best_z",
    "warning_count",
    "f1_missing",
    "f2_missing",
    "f6_missing",
)


@dataclass
class MatureEventRecord:
    """One fully matured historical touch event eligible for walk-forward fitting."""

    touch_event_id: str
    symbol: str
    box_id: str
    touch_date: str
    mature_date: str
    box_state: str
    warning_count: int
    features: np.ndarray
    y_fail: int
    triple_outcome: str  # HIT_TARGET | HIT_STOP | TIMEOUT
    realized_net_ret: float
    realized_gross_ret: float
    y_tail_exit: int


@dataclass
class ProbabilityForecast:
    """Calibrated multi-head forecast with uncertainty, effective sample size, and cold-start tag."""

    model_name: str
    p_fail: float
    se_fail: float
    p_win: float
    p_loss: float
    p_to: float
    se_win: float
    p_tail: float
    se_tail: float
    es_tail: float  # negative return magnitude, e.g. -0.115
    g_to_est: float  # conditional mean return on TIMEOUT
    n_mature: int
    n_eff: float
    cold_start: bool
    raw_logits: Dict[str, float] = field(default_factory=dict)


def extract_feature_vector(
    factors: FactorSnapshot,
    warning_count: int,
) -> np.ndarray:
    """Map FactorSnapshot + warning count into a fixed-length finite numeric feature vector."""

    def _clean(val: float, default: float = 0.0, clip_abs: float = 5.0) -> float:
        if not math.isfinite(val):
            return default
        return float(np.clip(val, -clip_abs, clip_abs))

    return np.array(
        [
            _clean(factors.f1_lower_drift, 0.0, 3.0),
            _clean(factors.f1_mid_drift, 0.0, 3.0),
            _clean(factors.f1_width_change, 0.0, 3.0),
            _clean(factors.f2_amp_slope, 0.0, 2.0),
            _clean(factors.f2_ttm_slope, 0.0, 5.0),
            _clean(factors.f3_sker_short, 0.0, 1.0),
            _clean(factors.f3_sker_long, 0.0, 1.0),
            _clean(factors.f4_eb_rate, factors.f4_peer_base_rate, 1.0),
            math.log1p(max(0, factors.f4_n_hist)),
            _clean(factors.f5_recovery_strength, 0.0, 4.0),
            1.0 if factors.f5_regime == "PIERCE_UNRECOVERED" else 0.0,
            _clean(factors.f6_best_z, 0.0, 4.0),
            float(min(warning_count, 5)),
            1.0 if factors.f1_missing else 0.0,
            1.0 if factors.f2_missing else 0.0,
            1.0 if factors.f6_missing else 0.0,
        ],
        dtype=float,
    )


def _sigmoid(z: np.ndarray) -> np.ndarray:
    zc = np.clip(z, -20.0, 20.0)
    return 1.0 / (1.0 + np.exp(-zc))


def _effective_sample_size(records: Sequence[MatureEventRecord]) -> float:
    """Cluster-adjusted effective sample size accounting for same-date multi-stock overlap."""
    n = len(records)
    if n == 0:
        return 0.0
    counts: Dict[str, int] = {}
    for r in records:
        counts[r.touch_date] = counts.get(r.touch_date, 0) + 1
    # Kish-style cluster inflation assuming intra-day cross-sectional correlation rho=0.25
    rho = 0.25
    sum_sq = sum(c * c for c in counts.values())
    mean_cluster_eff = (1.0 - rho) + rho * (sum_sq / float(n))
    return float(n / max(mean_cluster_eff, 1.0))


class _L2LogisticHead:
    """Pure-numpy L2-regularized binary logistic regression with chronological OOF Platt scaling."""

    def __init__(self, l2_reg: float = 2.5, max_iter: int = 35) -> None:
        self.l2_reg = l2_reg
        self.max_iter = max_iter
        self.mean_: Optional[np.ndarray] = None
        self.std_: Optional[np.ndarray] = None
        self.w_: Optional[np.ndarray] = None
        self.b_: float = 0.0
        self.platt_a_: float = 1.0
        self.platt_b_: float = 0.0
        self.base_rate_: float = 0.5
        self.fitted_: bool = False

    @staticmethod
    def _fit_raw(
        x_std: np.ndarray,
        y: np.ndarray,
        l2_reg: float,
        max_iter: int,
    ) -> Tuple[np.ndarray, float]:
        n, d = x_std.shape
        pos = float(np.clip(np.mean(y), 0.02, 0.98))
        b = math.log(pos / (1.0 - pos))
        w = np.zeros(d, dtype=float)
        # Damped Newton-IRLS (deterministic, fast, guaranteed convex)
        eye = np.eye(d + 1, dtype=float)
        reg = eye * l2_reg
        reg[0, 0] = 1e-4  # tiny intercept stabilization
        X_aug = np.hstack([np.ones((n, 1), dtype=float), x_std])
        theta = np.concatenate([[b], w])

        for _ in range(max_iter):
            logits = X_aug @ theta
            p = _sigmoid(logits)
            weights = np.clip(p * (1.0 - p), 1e-6, 0.25)
            grad = X_aug.T @ (p - y) + reg @ theta
            hess = (X_aug.T * weights) @ X_aug + reg
            try:
                step = np.linalg.solve(hess, grad)
            except np.linalg.LinAlgError:
                break
            theta = theta - step
            if float(np.max(np.abs(step))) < 1e-6:
                break

        return theta[1:], float(theta[0])

    @staticmethod
    def _fit_platt_1d(oof_logits: np.ndarray, y: np.ndarray) -> Tuple[float, float]:
        """Fit strictly regularized 1D Platt calibration on out-of-fold logits only."""
        if len(oof_logits) < 25 or len(np.unique(y)) < 2:
            return 1.0, 0.0
        # Regularize a toward 1.0 and b toward 0.0 to prevent overfitting small OOF sets
        a = 1.0
        b = 0.0
        reg_a = 2.0
        reg_b = 1.0
        for _ in range(25):
            z = np.clip(a * oof_logits + b, -15.0, 15.0)
            p = _sigmoid(z)
            w = np.clip(p * (1.0 - p), 1e-6, 0.25)
            g_a = float(np.dot(oof_logits, p - y) + reg_a * (a - 1.0))
            g_b = float(np.sum(p - y) + reg_b * b)
            h_aa = float(np.dot(w * oof_logits, oof_logits) + reg_a)
            h_ab = float(np.dot(w, oof_logits))
            h_bb = float(np.sum(w) + reg_b)
            det = h_aa * h_bb - h_ab * h_ab
            if abs(det) < 1e-12:
                break
            da = (h_bb * g_a - h_ab * g_b) / det
            db = (-h_ab * g_a + h_aa * g_b) / det
            a = float(np.clip(a - da, 0.25, 3.0))
            b = float(np.clip(b - db, -2.5, 2.5))
            if max(abs(da), abs(db)) < 1e-6:
                break
        return a, b

    def fit(self, X: np.ndarray, y: np.ndarray) -> None:
        n = len(y)
        self.base_rate_ = float(np.clip(np.mean(y) if n > 0 else 0.5, 0.02, 0.98))
        if n < 20 or len(np.unique(y)) < 2:
            self.fitted_ = False
            return

        # Chronological expanding OOF predictions for Layer-2 Platt calibration
        oof_logits: List[float] = []
        oof_y: List[float] = []
        if n >= 60:
            splits = [int(n * frac) for frac in (0.40, 0.55, 0.70, 0.85, 1.00)]
            for k in range(len(splits) - 1):
                tr_end = splits[k]
                va_end = splits[k + 1]
                if tr_end < 20 or va_end <= tr_end:
                    continue
                y_tr = y[:tr_end]
                if len(np.unique(y_tr)) < 2:
                    continue
                x_tr = X[:tr_end]
                mu = np.mean(x_tr, axis=0)
                sd = np.std(x_tr, axis=0)
                sd = np.where(sd < 1e-6, 1.0, sd)
                w_k, b_k = self._fit_raw((x_tr - mu) / sd, y_tr, self.l2_reg, self.max_iter)
                logits_va = ((X[tr_end:va_end] - mu) / sd) @ w_k + b_k
                oof_logits.extend(logits_va.tolist())
                oof_y.extend(y[tr_end:va_end].tolist())

        # Final Layer-1 fit on all available mature history <= t
        self.mean_ = np.mean(X, axis=0)
        sd = np.std(X, axis=0)
        self.std_ = np.where(sd < 1e-6, 1.0, sd)
        x_std = (X - self.mean_) / self.std_
        self.w_, self.b_ = self._fit_raw(x_std, y, self.l2_reg, self.max_iter)
        self.platt_a_, self.platt_b_ = self._fit_platt_1d(
            np.asarray(oof_logits, dtype=float),
            np.asarray(oof_y, dtype=float),
        )
        self.fitted_ = True

    def predict_one(self, x: np.ndarray) -> Tuple[float, float, float]:
        """Return (calibrated_prob, raw_logit, feature_distance_z)."""
        if not self.fitted_ or self.w_ is None or self.mean_ is None or self.std_ is None:
            p = self.base_rate_
            logit = math.log(p / (1.0 - p))
            return p, logit, 1.0
        z_vec = np.clip((x - self.mean_) / self.std_, -5.0, 5.0)
        raw_logit = float(np.dot(z_vec, self.w_) + self.b_)
        cal_logit = self.platt_a_ * raw_logit + self.platt_b_
        prob = float(np.clip(_sigmoid(np.array([cal_logit]))[0], 0.02, 0.98))
        dist = float(np.sqrt(np.mean(z_vec * z_vec)))
        return prob, raw_logit, dist


class HierarchicalEBModel:
    """Interpretable hierarchical Empirical-Bayes probability model stratified by state & warnings."""

    name = "hierarchical_eb"

    def __init__(self, prior_strength: float = 12.0) -> None:
        self.prior_strength = prior_strength
        self._records: List[MatureEventRecord] = []

    def fit(self, records: Sequence[MatureEventRecord]) -> None:
        self._records = list(records)

    @staticmethod
    def _bucket_key(box_state: str, warning_count: int) -> str:
        w_bin = "W0" if warning_count == 0 else ("W1" if warning_count == 1 else "W2+")
        return f"{box_state}|{w_bin}"

    def _shrunk_rate(self, bucket_vals: List[int], global_rate: float) -> Tuple[float, float]:
        k = len(bucket_vals)
        m = self.prior_strength
        p = (sum(bucket_vals) + m * global_rate) / (k + m)
        p = float(np.clip(p, 0.02, 0.98))
        se = math.sqrt(p * (1.0 - p) / max(k + 4.0, 4.0))
        return p, se

    def predict(
        self,
        factors: FactorSnapshot,
        warning: WarningAssessment,
        cfg: StrategyConfig,
    ) -> ProbabilityForecast:
        n = len(self._records)
        n_eff = _effective_sample_size(self._records)
        if n < cfg.min_mature_samples:
            return _cold_start_forecast(self.name, n, n_eff, cfg)

        g_fail = float(np.mean([r.y_fail for r in self._records]))
        g_win = float(np.mean([1 if r.triple_outcome == "HIT_TARGET" else 0 for r in self._records]))
        not_win = [r for r in self._records if r.triple_outcome != "HIT_TARGET"]
        g_loss_cond = float(
            np.mean([1 if r.triple_outcome == "HIT_STOP" else 0 for r in not_win])
            if not_win
            else 0.50
        )
        g_tail = float(np.mean([r.y_tail_exit for r in self._records]))

        key = self._bucket_key(warning.new_state, warning.warning_count)
        sub = [r for r in self._records if self._bucket_key(r.box_state, r.warning_count) == key]
        sub_not_win = [r for r in sub if r.triple_outcome != "HIT_TARGET"]

        p_fail, se_fail = self._shrunk_rate([r.y_fail for r in sub], g_fail)
        p_win, se_win = self._shrunk_rate(
            [1 if r.triple_outcome == "HIT_TARGET" else 0 for r in sub], g_win
        )
        p_loss_cond, _ = self._shrunk_rate(
            [1 if r.triple_outcome == "HIT_STOP" else 0 for r in sub_not_win], g_loss_cond
        )
        p_loss = float(np.clip((1.0 - p_win) * p_loss_cond, 0.01, 0.97))
        p_to = float(max(0.01, 1.0 - p_win - p_loss))
        # Renormalize strictly to 1.0
        tot = p_win + p_loss + p_to
        p_win, p_loss, p_to = p_win / tot, p_loss / tot, p_to / tot

        p_tail, se_tail = self._shrunk_rate([r.y_tail_exit for r in sub], g_tail)
        es_tail, g_to_est = _estimate_tail_and_timeout_returns(self._records, cfg)

        return ProbabilityForecast(
            model_name=self.name,
            p_fail=p_fail,
            se_fail=se_fail,
            p_win=p_win,
            p_loss=p_loss,
            p_to=p_to,
            se_win=se_win,
            p_tail=p_tail,
            se_tail=se_tail,
            es_tail=es_tail,
            g_to_est=g_to_est,
            n_mature=n,
            n_eff=n_eff,
            cold_start=False,
        )


class CalibratedLogisticModel:
    """Walk-forward L2 logistic model with OOF Platt scaling across three distinct heads."""

    name = "calibrated_logistic"

    def __init__(self, l2_reg: float = 3.0) -> None:
        self.fail_head = _L2LogisticHead(l2_reg=l2_reg)
        self.win_head = _L2LogisticHead(l2_reg=l2_reg)
        self.loss_cond_head = _L2LogisticHead(l2_reg=l2_reg)
        self.tail_head = _L2LogisticHead(l2_reg=l2_reg)
        self._records: List[MatureEventRecord] = []

    def fit(self, records: Sequence[MatureEventRecord]) -> None:
        self._records = list(records)
        if len(self._records) < 20:
            return
        X = np.vstack([r.features for r in self._records])
        y_fail = np.array([r.y_fail for r in self._records], dtype=float)
        y_win = np.array([1.0 if r.triple_outcome == "HIT_TARGET" else 0.0 for r in self._records])
        y_tail = np.array([r.y_tail_exit for r in self._records], dtype=float)

        self.fail_head.fit(X, y_fail)
        self.win_head.fit(X, y_win)
        self.tail_head.fit(X, y_tail)

        nw_idx = [i for i, r in enumerate(self._records) if r.triple_outcome != "HIT_TARGET"]
        if len(nw_idx) >= 20:
            X_nw = X[nw_idx]
            y_lc = np.array(
                [1.0 if self._records[i].triple_outcome == "HIT_STOP" else 0.0 for i in nw_idx]
            )
            self.loss_cond_head.fit(X_nw, y_lc)
        else:
            self.loss_cond_head.fitted_ = False
            self.loss_cond_head.base_rate_ = float(
                np.mean([1.0 if self._records[i].triple_outcome == "HIT_STOP" else 0.0 for i in nw_idx])
                if nw_idx
                else 0.50
            )

    def predict(
        self,
        factors: FactorSnapshot,
        warning: WarningAssessment,
        cfg: StrategyConfig,
    ) -> ProbabilityForecast:
        n = len(self._records)
        n_eff = _effective_sample_size(self._records)
        if n < cfg.min_mature_samples or not self.win_head.fitted_:
            return _cold_start_forecast(self.name, n, n_eff, cfg)

        x = extract_feature_vector(factors, warning.warning_count)
        p_fail, l_fail, dist_f = self.fail_head.predict_one(x)
        p_win, l_win, dist_w = self.win_head.predict_one(x)
        p_loss_cond, l_lc, _ = self.loss_cond_head.predict_one(x)
        p_tail, l_tail, dist_t = self.tail_head.predict_one(x)

        p_loss = float(np.clip((1.0 - p_win) * p_loss_cond, 0.01, 0.97))
        p_to = float(max(0.01, 1.0 - p_win - p_loss))
        tot = p_win + p_loss + p_to
        p_win, p_loss, p_to = p_win / tot, p_loss / tot, p_to / tot

        # Uncertainty combines sampling SE + missing-feature / extrapolation inflation
        miss_pen = 0.015 * (int(factors.f1_missing) + int(factors.f2_missing) + int(factors.f6_missing))
        se_fail = math.sqrt(p_fail * (1.0 - p_fail) / max(n_eff, 4.0)) * (1.0 + 0.15 * dist_f) + miss_pen
        se_win = math.sqrt(p_win * (1.0 - p_win) / max(n_eff, 4.0)) * (1.0 + 0.15 * dist_w) + miss_pen
        se_tail = math.sqrt(p_tail * (1.0 - p_tail) / max(n_eff, 4.0)) * (1.0 + 0.15 * dist_t) + miss_pen

        es_tail, g_to_est = _estimate_tail_and_timeout_returns(self._records, cfg)

        return ProbabilityForecast(
            model_name=self.name,
            p_fail=p_fail,
            se_fail=float(min(se_fail, 0.35)),
            p_win=p_win,
            p_loss=p_loss,
            p_to=p_to,
            se_win=float(min(se_win, 0.35)),
            p_tail=p_tail,
            se_tail=float(min(se_tail, 0.35)),
            es_tail=es_tail,
            g_to_est=g_to_est,
            n_mature=n,
            n_eff=n_eff,
            cold_start=False,
            raw_logits={"fail": l_fail, "win": l_win, "loss_cond": l_lc, "tail": l_tail},
        )


def _estimate_tail_and_timeout_returns(
    records: Sequence[MatureEventRecord],
    cfg: StrategyConfig,
) -> Tuple[float, float]:
    """Estimate conditional tail severity ES_tail and conditional timeout return g_to."""
    tail_rets = [r.realized_net_ret for r in records if r.y_tail_exit == 1 and math.isfinite(r.realized_net_ret)]
    prior_es = min(cfg.tail_loss_threshold - 0.03, -0.11)
    if tail_rets:
        k = len(tail_rets)
        es_tail = (sum(tail_rets) + 4.0 * prior_es) / (k + 4.0)
        es_tail = min(es_tail, cfg.tail_loss_threshold)
    else:
        es_tail = prior_es

    to_rets = [
        r.realized_net_ret
        for r in records
        if r.triple_outcome == "TIMEOUT" and math.isfinite(r.realized_net_ret)
    ]
    if to_rets:
        k_to = len(to_rets)
        g_to = (sum(to_rets) + 8.0 * 0.0) / (k_to + 8.0)
        g_to = float(np.clip(g_to, -0.05, 0.05))
    else:
        g_to = 0.0
    return float(es_tail), float(g_to)


def _cold_start_forecast(
    model_name: str,
    n_mature: int,
    n_eff: float,
    cfg: StrategyConfig,
) -> ProbabilityForecast:
    """Conservative cold-start output: never fabricates high-confidence edge or full sizing."""
    return ProbabilityForecast(
        model_name=model_name,
        p_fail=0.38,
        se_fail=0.16,
        p_win=0.34,
        p_loss=0.36,
        p_to=0.30,
        se_win=0.16,
        p_tail=0.14,
        se_tail=0.12,
        es_tail=min(cfg.tail_loss_threshold - 0.03, -0.11),
        g_to_est=0.0,
        n_mature=n_mature,
        n_eff=n_eff,
        cold_start=True,
    )


class WalkForwardProbabilityEngine:
    """Manages strictly embargoed mature-event ingestion, periodic refits, and dual-model forecasting."""

    def __init__(self, cfg: StrategyConfig, refit_every_n_events: int = 15) -> None:
        self.cfg = cfg
        self.refit_every_n_events = max(1, refit_every_n_events)
        self.eb_model = HierarchicalEBModel()
        self.log_model = CalibratedLogisticModel()
        self._mature_records: List[MatureEventRecord] = []
        self._events_since_refit: int = 0
        self._last_refit_count: int = 0

    @property
    def mature_count(self) -> int:
        return len(self._mature_records)

    @property
    def peer_base_win_rate(self) -> float:
        if not self._mature_records:
            return 0.45
        wins = sum(1 for r in self._mature_records if r.triple_outcome == "HIT_TARGET")
        # Shrink gently toward 0.45 during early warmup
        return float((wins + 6.0 * 0.45) / (len(self._mature_records) + 6.0))

    def add_mature_record(self, rec: MatureEventRecord, current_date: str) -> None:
        """Strictly verify causal maturity before admitting any training label."""
        if rec.mature_date > current_date:
            raise ValueError(
                f"Lookahead violation: attempted to train on mature_date={rec.mature_date} > current_date={current_date}"
            )
        self._mature_records.append(rec)
        self._events_since_refit += 1
        if (
            len(self._mature_records) >= self.cfg.min_mature_samples
            and (self._last_refit_count == 0 or self._events_since_refit >= self.refit_every_n_events)
        ):
            self.refit()

    def refit(self) -> None:
        self.eb_model.fit(self._mature_records)
        self.log_model.fit(self._mature_records)
        self._events_since_refit = 0
        self._last_refit_count = len(self._mature_records)

    def predict(
        self,
        factors: FactorSnapshot,
        warning: WarningAssessment,
    ) -> Tuple[ProbabilityForecast, ProbabilityForecast]:
        """Return (active_model_forecast, benchmark_eb_forecast) for OOS comparison."""
        eb_fc = self.eb_model.predict(factors, warning, self.cfg)
        log_fc = self.log_model.predict(factors, warning, self.cfg)
        if self.cfg.prob_model == "hierarchical_eb":
            return eb_fc, log_fc
        return log_fc, eb_fc
