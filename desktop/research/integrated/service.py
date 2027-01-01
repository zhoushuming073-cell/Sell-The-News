"""Isolated worker. Tauri supplies only the selected library's checked file paths."""

import sys, os, json, contextlib
from pathlib import Path

# Resolve the public package before putting the same-named desktop bridge
# on sys.path. Keep integrated/ first for its own expectations module.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from integrated import news_intel as intel_bridge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import Store, encode, cutoff, ticker, now, stamp
import expectations, industry, regime, valuation, market_inputs, news, daily, desktop_inputs, factor_quality, model_health


def run(store, p, files):
    at = cutoff(p.get("at"))
    op = p["op"]
    if op == "news_intel":
        return intel_bridge.run(store, p, at)
    # Cross-sectional diagnostics are caller-owned JSON and do not require a
    # symbol or any store reads.  Keeping this branch before ticker() makes the
    # operation useful for portfolio exports and prevents accidental data IO.
    if op == "factor_quality":
        return factor_quality.report(
            p.get("rows", []),
            factor=p.get("factor", "factor"),
            forward=p.get("forward", "forward_return"),
            group=p.get("group", "industry"),
            weight=p.get("weight", "weight"),
            min_group_size=p.get("min_group_size", 2),
        )
    if op == "model_health":
        return model_health.report(
            p.get("baseline", []),
            p.get("current", []),
            score=p.get("score", "score"),
            label=p.get("label", "label"),
            bins=p.get("bins", 10),
        )
    symbol = ticker(p["symbol"])
    files = files or {}
    if op == "estimates":
        return expectations.run(store, p, at)
    if op == "valuation":
        return valuation.run(
            store, dict(p, quote=market_inputs.quote(files, symbol, at)), at
        )
    if op == "regime":
        return regime.run(store, p, at, files)
    if op == "industry":
        return industry.run(store, p, at)
    if op == "news":
        return news.run(store, p, at)
    if op == "daily":
        return daily.run(store, p, at, files)
    raise ValueError("未知综合研究任务")


def desktop(store, p, files, engine):
    if p["op"] == "desk":
        import desk

        return desk.dispatch(store, engine, p, files)
    if p["op"] == "news_intel":
        # This path needs neither a market library nor a symbol for global queries.
        if p.get("at"):
            raise ValueError("事件时间线仅显示本机最新记录，不能用于历史回放")
        if p.get("action") == "timeline":
            from intelligence import timeline

            return timeline(store, engine, p)
        if p.get("action") == "sync_sec":
            if hasattr(engine, "headlines"):
                with engine.headlines.supplement(engine, store):
                    return intel_bridge.sync_sec(store, engine, p)
            return intel_bridge.sync_sec(store, engine, p)
        if p.get("action", "status") not in ("status", "search"):
            raise ValueError("请从新闻情报选择已配置的来源")
        return run(store, p, {})

    if p["op"] == "agent":
        import agent

        return agent.run(store, engine, p, files)
    op = p["op"]
    at = cutoff(p.get("at"))
    symbol = ticker(p["symbol"])
    replay = bool(p.get("at"))
    if replay and stamp(p["at"] + "T16:00" if len(p["at"]) == 10 else p["at"]) > now():
        raise ValueError("回放时间不能晚于当前纽约时间")
    if replay and (
        p.get("action", "read") not in ("read", "preview", "calculate") or "quotes" in p
    ):
        raise ValueError("回放时点只读")
    if op == "supply":
        return desktop_inputs.supply(store, engine, p, at)
    if not replay:
        desktop_inputs.sync(store, engine, at, symbol)
    if op in ("daily", "regime"):
        files["sessions"] = desktop_inputs.sessions(
            store, engine, at if replay else None
        )
        if replay:
            # Intraday partitions lack an ingestion timestamp. Replay uses captured quotes.
            files["minutes"] = []
    if op == "valuation" and p.get("action") == "sync" and not p.get("key"):
        import requests

        try:
            with requests.Session() as client:
                client.trust_env = False
                resp = engine.finn(client, "stock/price-target", {"symbol": symbol})
                if resp.status_code in (401, 403):
                    raise engine.Problem()
                if resp.status_code != 200:
                    raise ValueError("Finnhub 暂不可用或配额不足")
                data = valuation.target_fields(symbol, resp.json())
        except engine.Problem:
            raise ValueError(
                "本地 Finnhub 未配置或缺少目标价权限，可手录带来源的目标价"
            ) from None
        valuation.record_consensus(store, symbol, data, False)
        p = dict(p, action="read")
    return run(store, p, files)


if __name__ == "__main__":
    os.umask(0o077)
    with contextlib.redirect_stdout(sys.stderr):
        try:
            sys.path.append(str(Path(__file__).resolve().parent.parent))
            import engine

            p = json.load(sys.stdin)
            files = p.pop("files", {})
            store = Store(engine.ROOT / "Integrated")
            with contextlib.closing(store.db):
                result = encode(dict(value=desktop(store, p, files, engine)))
        except Exception as exc:
            reason = "请检查输入、研究环境或数据源"
            if (
                type(exc) is ValueError
                and any("一" <= c <= "龥" for c in str(exc))
                and "://" not in str(exc)
            ):
                reason = str(exc)[:160]
            result = encode(dict(error=reason))
    print(result)
