"""Offline public-data macro validation. Never read a watchlist, key or portfolio."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research"))

import economy
import macro_archive as archive
import macro_environment as environment
import macro_model as model


def day(raw: str) -> str:
    try:
        date = dt.date.fromisoformat(raw)
    except ValueError:
        raise argparse.ArgumentTypeError("日期格式应为 YYYY-MM-DD") from None
    if str(date) != raw or raw < model.ARCHIVE_START or date > economy.today():
        raise argparse.ArgumentTypeError("日期需在 2005-01-01 与当前美东日期之间")
    return raw


def past_only(archives, cut):
    """Simulate an archive with no knowledge of any correction after the cutoff."""
    out = {}
    for code, data in archives.items():
        if data["since"] > cut:
            continue
        rows = [
            [d, start, finish if finish < cut else "9999-12-31", value]
            for d, start, finish, value in data["rows"]
            if d <= cut and start <= cut
        ]
        if rows:
            out[code] = dict(data, through=min(cut, data["through"]), rows=rows)
    return out


def audit(archives, cut, check):
    report = environment.build(archives, cut, live=False)
    if check:
        # Sources also expose local file metadata, which is allowed to differ.
        truncated = environment.build(past_only(archives, cut), cut, live=False)
        for field in (
            "activity",
            "breadth",
            "curve",
            "prices",
            "axes",
            "scenarios",
            "priorities",
            "audit",
        ):
            if report[field] != truncated[field]:
                raise RuntimeError(f"{cut} 回放受未来版本影响，字段 {field}")
    head, score = report["head"], report["audit"]
    for row in score["history"]:
        if row["cut"] > cut:
            raise RuntimeError("决策日越界")
        for key in ("cycle", "curve"):
            value = row.get(key)
            if value is None:
                continue
            if model.month(value["period"]) >= model.month(row["cut"]) or not 0 <= value["p"] <= 1:
                raise RuntimeError("未结束观察月或概率越界")
            if model.month(value["target"]) - model.month(value["period"]) != (
                12 if key == "curve" else 0
            ):
                raise RuntimeError("目标月份偏移错误")
    confirmation = score.get("confirmation")
    if confirmation and (
        confirmation["n"] != confirmation["confirmed"] + confirmation["abstained"]
        or confirmation["recessionN"]
        != confirmation["hit"] + confirmation["skipped"] + confirmation["missed"]
    ):
        raise RuntimeError("方向确认样本数不守恒")
    return {
        "asof": cut,
        "sourceStatus": dict(Counter(s["status"] for s in report["sources"])),
        "cycle": {
            k: head[k]
            for k in (
                "period",
                "label",
                "confirmed",
                "probability",
                "inputs",
                "speed",
                "up",
                "down",
                "covered",
            )
        },
        "curve": head["future"],
        "origins": len(score["history"]),
        "scored": {k: score.get(k) for k in ("activity", "forecast", "confirmation")},
        "futureVersionsRemovedAndCompared": check,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--root",
        type=Path,
        default=Path.home() / "Library/Application Support/com.sellthenews.desktop/Research",
        help="Research 数据目录",
    )
    ap.add_argument(
        "--asof",
        type=day,
        action="append",
        help="美东日终 YYYY-MM-DD，可重复传入。今日为当前已归档版本",
    )
    ap.add_argument(
        "--verify", action="store_true", help="删除截止日后的版本后再次独立估计并比较（仅内存）"
    )
    args = ap.parse_args()
    data = archive.read_all(SimpleNamespace(ROOT=args.root))
    if not data:
        ap.error("没有可读取的宏观版本，请先打开研究中心，等待建档完成")
    records = [audit(data, d, args.verify) for d in (args.asof or [str(economy.today())])]
    print(
        json.dumps(
            {
                "scope": "ALFRED only",
                "catalog": len(archive.CODES),
                "files": len(data),
                "results": records,
            },
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
