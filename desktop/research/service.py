"""Single-request JSON protocol; stdout is reserved for a single response."""

import contextlib, sys, json, os, socket
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import Store, encode, cutoff, ticker
import analysis_local, fundamentals, relations, macro, learning


def run(store, p, files):
    at = cutoff(p.get("at"))
    op = p["op"]
    if op == "estimates":
        import expectations

        return expectations.run(store, p, at)
    if op == "valuation":
        import valuation, market_inputs

        quote = market_inputs.quote(files or {}, ticker(p["symbol"]), at)
        return valuation.run(store, dict(p, quote=quote), at)
    if op == "regime":
        import regime

        return regime.run(store, p, at, files or {})
    if op == "industry":
        import industry

        return industry.run(store, p, at)
    if op == "news":
        import news

        return news.run(store, p, at)
    if op == "daily":
        import daily

        return daily.run(store, p, at, files or {})
    if op == "sec":
        return fundamentals.sync(store, p)
    if op == "preview":
        return macro.preview(store)
    if op == "macro":
        return macro.sync(store, p)
    if op == "models":
        return analysis_local.models()
    if op == "ai":
        return analysis_local.analyze(store, p, at)
    if op == "edge":
        relations.add(store, p)
        return {"saved": 1}
    if op == "train":
        return learning.train(store, p, files, at)
    if op == "original":
        return {"text": store.original(int(p["id"]), at)}
    if op == "view":
        sym = ticker(p["symbol"])
        sec = store.read("sec", at, sym)
        for row in sec:
            for field in ("discussion", "risks"):
                row["data"][field] = row["data"][field][:1500]
        try:
            graph = relations.graph(store, at, sym)
        except ImportError:
            graph = dict(
                nodes=[], edges=[], links=[], error="NetworkX 未安装，请修复研究环境"
            )
        return dict(
            at=at,
            sec=sec,
            macro=macro.panel(store, at),
            preview={}
            if p.get("at")
            else {r["symbol"]: r["data"] for r in store.read("preview", at)},
            ai=store.read("ai", at, sym)[:20],
            graph=graph,
            runs=store.read("ml", at)[:20],
            root=str(store.path),
        )
    raise ValueError("未知研究指令")


if __name__ == "__main__":
    os.umask(0o077)
    socket.setdefaulttimeout(45)
    with contextlib.redirect_stdout(sys.stderr):
        try:
            req = json.load(sys.stdin)
            out = run(Store(sys.argv[1]), req["input"], req["files"])
            result = encode(dict(ok=True, data=out))
        except Exception as e:
            # Never return upstream messages that may embed request headers or URLs.
            reason = (
                str(e)
                if isinstance(e, ValueError)
                and e.__traceback__.tb_next
                and any("\u4e00" <= c <= "\u9fff" for c in str(e))
                else "检查输入、数据、网络和依赖"
            )
            if "api_key" in reason.lower() or "http://" in reason:
                reason = "服务请求失败"
            result = encode(
                dict(ok=False, error=f"{reason[:210]} ({type(e).__name__})")
            )
    print(result)
