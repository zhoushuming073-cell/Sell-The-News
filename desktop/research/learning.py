"""Research-only rolling model. No LEAN imports, execution, or network here."""

from pathlib import Path
from common import ticker, now, digest, encode, NY
import datetime as dt
import uuid


def panel(files, names, end):
    import duckdb
    import pandas as pd

    if not all(files.get(k) for k in ("raw", "calendar", "actions")):
        raise ValueError("需要未复权日线、交易日历及公司行动表")
    with duckdb.connect(
        config={
            "threads": 2,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as db:
        if (
            files.get("master")
            and db.execute(
                """SELECT symbol FROM read_parquet(?) WHERE symbol IN (SELECT unnest(?))
        GROUP BY symbol HAVING count(DISTINCT asset_id)>1""",
                [files["master"], names],
            ).fetchall()
        ):
            raise ValueError("股票池存在代码复用，请移除后重试")
        dates = db.execute(
            "SELECT DISTINCT trade_date FROM read_parquet(?) WHERE trade_date<=? ORDER BY trade_date DESC LIMIT 1250",
            [files["calendar"], end],
        ).df()
        idx = pd.DatetimeIndex(dates.trade_date).sort_values()
        if len(idx) < 160:
            raise ValueError("最少需要 160 个交易日")
        df = db.execute(
            """SELECT DISTINCT ON(symbol,trade_date) trade_date,symbol,close FROM read_parquet(?)
            WHERE symbol IN (SELECT unnest(?)) AND trade_date BETWEEN ? AND ?
            AND close>0 AND isfinite(close) ORDER BY symbol,trade_date,ingested_at DESC,close DESC""",
            [files["raw"], names, idx[0], idx[-1]],
        ).df()
        df.index = pd.to_datetime(df.pop("trade_date"))
        prices = df.pivot(columns="symbol", values="close").reindex(idx).astype(float)
        if len(prices.columns) < 2:
            raise ValueError("至少需要两只有行情的股票")
        splits = db.execute(
            """SELECT DISTINCT ON(action_id) symbol, coalesce(ex_date,effective_date,process_date) AS d,
            new_rate,old_rate FROM read_parquet(?) WHERE symbol IN (SELECT unnest(?))
            AND action_type IN ('forward_split','reverse_split') ORDER BY action_id,ingested_at DESC""",
            [files["actions"], names],
        ).fetchall()
        for sym, day, new, old in splits:
            if sym in prices and day and idx[0] <= pd.Timestamp(day) <= idx[-1]:
                if not new or not old or min(new, old) < 0:
                    raise ValueError("拆股比例无效")
                prices.loc[pd.Timestamp(day) :, sym] *= float(new / old)
    return prices


def macro_features(store, index):
    """Only released vintages, never the CSV preview. Late revisions to old periods
    must not replace the latest period's observation."""
    import pandas as pd
    from common import stamp

    result = {}
    for name in ("DGS10", "FEDFUNDS", "VIXCLS", "UNRATE"):
        cursor = iter(
            store.db.execute(
                """
            SELECT available,period,json_extract(payload,'$.value') AS val
            FROM records WHERE kind='macro' AND symbol=? AND available<=?
            ORDER BY available,id""",
                (name, stamp(str(index[-1].date()))),
            )
        )
        obs = next(cursor, None)
        if obs is None:
            continue
        latest = {}
        values = []
        for day in index:
            boundary = stamp(str(day.date()))
            while obs and obs["available"] <= boundary:
                if obs["val"] is None:
                    latest.pop(obs["period"], None)
                else:
                    latest[obs["period"]] = obs["val"]
                obs = next(cursor, None)
            values.append(latest[max(latest)] if latest else None)
        result[name] = pd.Series(values, index=index, dtype=float)
    return result


def samples(prices, h, store):
    import pandas as pd
    import numpy as np

    common = macro_features(store, prices.index)
    pieces = []
    for s, px in prices.items():
        daily = px.pct_change(fill_method=None)
        f = pd.DataFrame(
            {
                **common,
                "mom5": px.pct_change(5, fill_method=None),
                "mom20": px.pct_change(20, fill_method=None),
                "vol20": daily.rolling(20).std(),
                "price_ma": px / px.rolling(20).mean() - 1,
                "y": px.shift(-h) / px - 1,
            }
        )
        # Carry forward only observations available before the trading day starts.
        rows = store.db.execute(
            """SELECT available,json_extract(payload,'$.metrics.margin') AS m FROM records
            WHERE kind='sec' AND symbol=? AND m IS NOT NULL ORDER BY available,id""",
            (s,),
        ).fetchall()
        if rows:
            v = pd.Series(
                [r["m"] for r in rows],
                index=pd.DatetimeIndex([r["available"] for r in rows])
                .tz_convert(NY)
                .tz_localize(None),
            )
            f["margin"] = v[~v.index.duplicated(keep="last")].reindex(
                f.index, method="ffill"
            )
        f["instrument"] = s
        pieces.append(f.rename_axis("datetime").reset_index())
    return (
        pd.concat(pieces)
        .set_index(["datetime", "instrument"])
        .sort_index()
        .replace([np.inf, -np.inf], np.nan)
        .dropna(subset=["vol20", "price_ma"])
    )


def train(store, p, files, at):
    import datetime
    import pandas as pd
    import lightgbm as lgb
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP

    names = sorted({ticker(s) for s in p["symbols"].split(",")})
    h = int(p["horizon"])
    if h not in (5, 20) or not 2 <= len(names) <= 32:
        raise ValueError("使用 2 至 32 个代码，周期为 5 或 20 日")
    end = dt.datetime.fromisoformat(at).astimezone(NY)
    day = end.date() - datetime.timedelta(days=int(end.hour < 16))
    prices = panel(files, names, day)
    idx = prices.index
    frame = samples(prices, h, store)
    columns = [c for c in frame.columns if c != "y"]
    if frame.empty:
        raise ValueError("有效样本不足")
    handler = DataHandlerLP.from_df(frame)
    start = max(100 + h, len(idx) - 126)
    folds = []
    results = []
    uid = uuid.uuid4().hex
    directory = store.path / "models" / uid
    directory.mkdir(parents=True)
    options = dict(
        objective="regression",
        num_leaves=7,
        learning_rate=0.04,
        num_threads=2,
        seed=42,
        deterministic=True,
        force_col_wise=True,
        verbosity=-1,
    )
    rounds = min(150, max(10, int(p.get("rounds", 40))))
    for k in range(start, len(idx), 42):
        first, last = idx[max(0, k - 504 - h)], idx[k - h - 1]
        test_start, test_end = idx[k], idx[min(k + 41, len(idx) - 1)]
        ds = DatasetH(
            handler=handler,
            segments={"train": (first, last), "test": (test_start, test_end)},
        )
        train, test = ds.prepare(["train", "test"], col_set="__all")
        train = train.dropna(subset=["y"])
        if len(train) < 100 or test.empty:
            continue
        active = [c for c in columns if train[c].notna().any()]
        model = lgb.train(
            options, lgb.Dataset(train[active], label=train.y), num_boost_round=rounds
        )
        model.save_model(str(directory / f"{k}.txt"))
        out = test[["y"]].copy()
        out["prediction"] = model.predict(test[active], num_threads=2)
        results.append(out)
        folds.append(
            dict(
                trainStart=str(first.date()),
                trainEnd=str(last.date()),
                labelEnd=str(idx[k - 1].date()),
                testStart=str(test_start.date()),
                testEnd=str(test_end.date()),
                n=len(train),
                features=active,
            )
        )
    if not results:
        raise ValueError("样本不足，无法执行时间隔离后的滚动训练")
    res = (
        pd.concat(results)
        .reset_index()
        .rename(columns={"datetime": "date", "instrument": "symbol", "y": "realized"})
    )
    res["rank"] = (
        res.groupby("date").prediction.rank(method="first", ascending=False).astype(int)
    )
    res["horizon"] = h
    res = res.sort_values(["date", "rank"])
    scored = res.dropna(subset=["realized"])
    if scored.empty:
        raise ValueError("缺少可验证的样本外标签")
    res.drop(columns="realized").to_csv(directory / "predictions.csv", index=False)
    res.to_csv(directory / "evaluation.csv", index=False)
    # Bundle closed-over predictions as plain Python for the existing offline project importer.
    lookup = {
        str(d.date()): {s: round(float(v), 9) for s, v in zip(g.symbol, g.prediction)}
        for d, g in res.groupby("date")
    }
    code = (
        "SCORES = "
        + repr(lookup)
        + "\n"
        + Path(__file__).with_name("signal.txt").read_text()
    )
    (directory / "main.py").write_text(code)
    report = dict(
        version=uid,
        names=names,
        horizon=h,
        rounds=rounds,
        folds=folds,
        features=columns,
        importance=dict(
            zip(active, model.feature_importance(importance_type="gain").tolist())
        ),
        mae=float((scored.prediction - scored.realized).abs().mean()),
        baseline=float(scored.realized.abs().mean()),
        n=len(scored),
        unscored=len(res) - len(scored),
        day=str(res.date.max().date()),
        ranking=list(lookup[str(res.date.max().date())].items()),
        params=options,
        path=str(directory),
        panelHash=digest(frame.to_csv()),
        outputHash=digest(code),
    )
    t = now()
    with store.db:
        store.put(
            "ml",
            "POOL",
            uid,
            report["day"],
            None,
            t,
            "local:qlib-lightgbm",
            encode(report),
            report,
        )
    return dict(saved=1, report=report)
