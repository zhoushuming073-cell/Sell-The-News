"""Reversible preference learning. Never changes prices, frozen predictions or order signals.

Each skill has its own kernel and target. Qualitative labels give a direction
only. Calibrated score residuals and the subsequent break path are separate.
"""

from __future__ import annotations

import datetime as dt
import struct
from collections import defaultdict

import numpy as np

# name -> (skill, direction); direction 0 is an annotation with no supervision.
TAGS = {
    "通道太窄": ("宽度", -1),
    "宽度合适": ("宽度", 1),
    "震荡不足": ("往返", -1),
    "单日波动": ("噪声", -1),
    "下沿无支撑": ("支撑", -1),
    "有效支撑": ("支撑", 1),
    "通道画错": ("结构", -1),
    "不是通道": ("结构", -1),
    "完美箱体": ("形态", 1),
    "买点太高": ("位置", -1),
    "买点太早": ("时机", -1),
    "买点太晚": ("晚点", -1),
    "完美回踩": ("位置", 1),
    "完美买点": ("时机", 1),
    "短破收回": ("后续", 1),
    "持续失效": ("后续", -1),
}
DIMS = {
    "宽度": [0, 1],
    "往返": [3, 4, 5, 6],
    "支撑": [8, 10, 14, 17],
    "噪声": [6, 7, 3],
    "结构": list(range(12)),
    "形态": list(range(12)) + list(range(18, 26)),
    "位置": [12, 13, 14, 17],
    "时机": [12, 13, 14, 15, 16, 17],
    "晚点": [12, 14, 15, 16],
    "买点": list(range(12, 18)),
    "复核": list(range(26)),
    "后续": list(range(18)),
    "箱体改分": list(range(12)) + list(range(18, 26)),
    "下沿改分": list(range(12, 18)),
    "无通道形态": list(range(12)) + list(range(18, 26)),
    "无通道位置": list(range(12, 18)),
    "判定": list(range(12)),
    "方向": [2, 3, 4, 5],
    "标记": [12, 13, 14, 15, 16, 17],
    "上轨修正": [1, 2, 3, 9, 11],
    "下轨修正": [1, 2, 3, 8, 10],
}
GROUPS = {
    "entry": {"位置", "时机", "晚点", "买点", "下沿改分", "标记"},
    "rank": {"复核"},
    "risk": {"后续"},
    "direction": {"方向"},
    "upper": {"上轨修正"},
    "lower": {"下轨修正"},
    "absent_shape": {"无通道形态"},
    "absent_entry": {"无通道位置"},
}


def axis(skill):
    return next((k for k, v in GROUPS.items() if skill in v), "shape")


def vector(blob):
    return list(struct.unpack("<26f", blob)) if blob else None


def training_rows(facts, tags):
    """Translate deliberate human actions to examples without filling missing grades."""
    groups = defaultdict(list)
    for item in facts:
        x = item["profile"]
        if x is None:
            continue
        doc = item["doc"]
        raw = item["raw"]
        risk = item["risk"]

        def add(skill, y, item=item, x=x):
            groups[skill].append((item["id"], item["symbol"], item["day"], x, y))

        if risk:
            for tag in doc.get("tags", []):
                if tag in TAGS and TAGS[tag][0] == "后续":
                    add("后续", TAGS[tag][1])
            continue
        labels = defaultdict(list)
        for tag in doc.get("tags", []):
            skill, sign = tags[tag]
            if sign and skill != "后续":
                labels[skill].append(sign)
        for skill, values in labels.items():
            add(skill, sum(values) / len(values))
        # When V0 declined a channel there is no frozen score to correct.
        # Learn the user's explicit 0..100 assessment on its own signed scale,
        # exclusively for ranking unrecognised patterns. Never fill a blank.
        if (v := doc.get("shape")) is not None:
            if raw.get("shape") is None:
                add("无通道形态", v / 50 - 1)
            else:
                add("箱体改分", (v - raw["shape"]) / 20)
        if (v := doc.get("entry")) is not None:
            if raw.get("entry") is None:
                add("无通道位置", v / 50 - 1)
            else:
                add("下沿改分", (v - raw["entry"]) / 20)
        if (v := doc.get("direction")) is not None:
            add("判定", -1 if v == "absent" else 1)
            if v != "absent":
                add("方向", {"up": 1, "range": 0, "down": -1}[v])
        if doc.get("decision") in ("keep", "reject"):
            add("复核", 1 if doc["decision"] == "keep" else -1)
        drawing = doc.get("drawing", {})
        for b in drawing.get("buys", []):
            if b["date"] == item["day"] and doc.get("entry") is None:
                if b.get("score") is not None and raw.get("entry") is not None:
                    add("标记", (b["score"] - raw["entry"]) / 20)
                elif b.get("score") is not None:
                    add("无通道位置", b["score"] / 50 - 1)
                else:
                    add("标记", 1.0)
        for key, label in (("lower", "下轨修正"), ("upper", "上轨修正")):
            if key in drawing and raw.get("v0") and drawing[key]["end"] == item["day"]:
                _a, b, _c, d = raw["v0"]
                add(
                    label,
                    max(
                        -1.0,
                        min(
                            1.0,
                            (drawing[key]["b"] - (b if key == "lower" else d))
                            / (d - b),
                        ),
                    ),
                )
    return groups


def kernel(query, anchors, skill, bw):
    focus = DIMS[skill]
    q = np.asarray(query, float)
    a = np.asarray(anchors, float)

    def dist(dims):
        s = q[:, dims]
        t = a[:, dims]
        sq = (s * s).sum(1)[:, None] + (t * t).sum(1) - 2 * s @ t.T
        return np.maximum(0.0, sq / len(dims))

    # Keep shape and entry targets independent. Similar charts across issuers
    # can influence each other, dates and names are not model inputs.
    context = {
        "entry": list(range(12, 26)),
        "shape": list(range(12)) + list(range(18, 26)),
    }.get(axis(skill).removeprefix("absent_"), list(range(26)))
    return np.exp(-(0.84 * dist(focus) + 0.16 * dist(context)) / (2 * bw * bw))


def train_head(skill, samples, width=0.34, ridge=0.85):
    # Retain a bounded number of anchors per head, no repeated voting on edits.
    rows = samples[-512:]
    x = np.asarray([r[3] for r in rows], float)
    y = np.array([r[4] for r in rows], float)
    k = kernel(x, x, skill, width)
    alpha = np.linalg.solve(k + ridge * np.eye(len(k)), y)
    if not np.isfinite(alpha).all():
        raise ValueError("训练失败，保留原版")
    return {"x": x.tolist(), "a": alpha.tolist(), "width": width, "n": len(x)}


def infer(head, skill, x):
    return kernel(x, head["x"], skill, head["width"]) @ np.asarray(head["a"])


def quick(facts, tags):
    return {s: train_head(s, rows) for s, rows in training_rows(facts, tags).items()}


def issuer(s):
    return {
        "GOOGL": "GOOG",
        "BRK.A": "BRK.B",
        "BF.A": "BF.B",
        "FOX": "FOXA",
        "NWS": "NWSA",
        "UA": "UAA",
    }.get(s, s)


def validate(groups, cancelled=lambda: False):
    """Held-out, chronologically later issuers; separate inner tuning and test periods."""
    weights = {}
    checks = {}
    for skill, items in groups.items():
        if cancelled():
            raise InterruptedError("训练已取消")
        items = sorted(items, key=lambda r: (r[2], r[0]))[-512:]
        days = sorted({r[2] for r in items})
        if len(days) < 3:
            weights[skill] = train_head(skill, items)
            checks[skill] = {"n": len(items), "tested": 0, "reason": "需要多个日期"}
            continue
        border = days[max(1, int(len(days) * 0.75))]
        hold = [r for r in items if r[2] >= border]
        reserved = {issuer(r[1]) for r in hold}
        # Keep a three-week gap when the examples include a follow-up path.
        gap = 21 if skill == "后续" else 0
        embargo = (dt.date.fromisoformat(border) - dt.timedelta(days=gap)).isoformat()
        training = [r for r in items if issuer(r[1]) not in reserved and r[2] < embargo]
        if len(hold) < 3 or len(training) < 6 or len(reserved) < 2:
            weights[skill] = train_head(skill, items)
            checks[skill] = {"n": len(items), "tested": 0, "reason": "独立样本不足"}
            continue

        def error(test, tr, w, skill=skill):
            y = np.array([v[4] for v in test])
            pred = infer(train_head(skill, tr, w), skill, [v[3] for v in test])
            return float(np.mean(abs(pred - y)))

        split = int(len(training) * 0.7)
        inner = training[split:]
        inner_reserved = {issuer(r[1]) for r in inner}
        early = [
            r
            for r in training[:split]
            if r[2] < inner[0][2] and issuer(r[1]) not in inner_reserved
        ]
        w = (
            min([0.21, 0.34, 0.54], key=lambda value: error(inner, early, value))
            if len(early) >= 4
            else 0.34
        )
        # Retain paired, genuinely held-out examples. Never show in-sample
        # predictions of the final refit as evidence of an improvement.
        unit = (
            20
            if skill in ("箱体改分", "下沿改分")
            else 50
            if skill.startswith("无通道")
            else 1
        )
        features = [v[3] for v in hold]
        target = np.array([v[4] for v in hold]) * unit
        predicted = infer(train_head(skill, training, w), skill, features) * unit
        online = (
            predicted
            if w == 0.34
            else infer(train_head(skill, training, 0.34), skill, features) * unit
        )
        old_error = np.abs(online - target)
        base_error = np.abs(target)
        new_error = np.abs(predicted - target)
        gain = base_error - new_error
        # A small, balanced selection ordered by deterioration first.
        order = np.argsort(gain, kind="stable")
        chosen = list(dict.fromkeys([*order[:2], *order[-2:]]))
        examples = [
            {
                "id": hold[i][0],
                "symbol": hold[i][1],
                "day": hold[i][2],
                "base": float(base_error[i]),
                "candidate": float(new_error[i]),
                "online": float(old_error[i]),
            }
            for i in chosen
        ]
        checks[skill] = {
            "n": len(items),
            "tested": len(hold),
            "cut": border,
            "baseline": float(base_error.mean()),
            "online": float(old_error.mean()),
            "loss": float(new_error.mean()),
            "width": w,
            "trained": len(training),
            "issuers": len(reserved),
            "improved": int(np.count_nonzero(gain > 1e-6)),
            "worse": int(np.count_nonzero(gain < -1e-6)),
            "unit": "分" if unit > 1 else "偏好方向",
            "examples": examples,
            "validationIds": [row[0] for row in hold],
            "trainIds": [row[0] for row in training],
        }
        weights[skill] = train_head(skill, items, w)
    return weights, checks


def effects(weights, profiles):
    """Return bounded contributions. No calibrated trading probabilities are claimed."""
    n = len(profiles)
    sums = defaultdict(lambda: np.zeros(n))
    for skill, head in weights.items():
        pred = infer(head, skill, profiles)
        sums[axis(skill)] += pred * (20 if skill in ("箱体改分", "下沿改分") else 16)
    return {k: np.clip(v, -30.0, 30.0) for k, v in sums.items()}


def scores(raw, change):
    def bump(name, v):
        if raw.get(name) is None:
            return None
        return round(max(0, min(100, raw[name] + v)), 2)

    ds = change.get("shape", 0)
    de = change.get("entry", 0)
    if raw.get("v0") is None:
        ds = max(-30, min(30, ds + change.get("absent_shape", 0)))
        de = max(-30, min(30, de + change.get("absent_entry", 0)))
    rank = change.get("rank", 0)
    return {
        "shape": bump("shape", ds),
        "entry": bump("entry", de),
        "v18": bump("v18", 0.45 * ds + 0.55 * de),
        "risk": round(change.get("risk", 0), 2),
        "relevance": round(rank, 2),
        "structure": round(ds, 2),
        "timing": round(de, 2),
        "direction": round(change.get("direction", 0), 2),
        "upper": round(change.get("upper", 0) / 16, 4),
        "lower": round(change.get("lower", 0) / 16, 4),
    }
