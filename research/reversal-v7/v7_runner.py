"""Minimal V7 research loop entry points.

This command intentionally does not touch the desktop client. It exposes the
point-in-time shape analysis and OOF fusion so a future UI can call the same
research layer without duplicating time-boundary rules.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from fusion import fit_oof
from shape import ChannelDetector


def analyze(close: list[float]) -> dict:
    return ChannelDetector().analyze(np.asarray(close, dtype=float)).to_dict()


def fit_fusion(path: Path) -> dict:
    rows = []
    targets = []
    folds = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        rows.append(item["features"])
        targets.append(item["target"])
        folds.append(item["fold"])
    if not rows:
        raise ValueError("OOF JSONL is empty")
    model = fit_oof(np.asarray(rows), np.asarray(targets), np.asarray(folds))
    return {
        "version": model.version if hasattr(model, "version") else "v7-fusion-1",
        "feature_names": list(model.feature_names),
        "weights": list(model.weights),
        "intercept": model.intercept,
        "validation_rows": model.validation_rows,
        "fallback_to_market": model.fallback_to_market,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    shape = sub.add_parser("shape")
    shape.add_argument("prices", type=Path, help="JSON array of prices")
    fusion = sub.add_parser("fit-fusion")
    fusion.add_argument("oof", type=Path, help="JSONL with features, target and fold")
    args = parser.parse_args()
    if args.command == "shape":
        print(
            json.dumps(
                analyze(json.loads(args.prices.read_text())),
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(json.dumps(fit_fusion(args.oof), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
