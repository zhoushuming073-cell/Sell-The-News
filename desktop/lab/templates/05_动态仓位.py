from statistics import stdev

PARAMS = {"window": 20, "risk": 0.15, "cap": 0.9, "trend": True}


def on_close(ctx):
    n = ctx.params["window"]
    for s in ctx.bars:
        x = ctx.history(s, n + 1)
        if len(x) <= n:
            continue
        vol = stdev(b / a - 1 for a, b in zip(x, x[1:])) * 252**0.5
        w = min(ctx.params["cap"], ctx.params["risk"] / max(vol, 0.001))
        if ctx.params["trend"] and x[-1] < sum(x) / len(x):
            w *= 0.5
        ctx.target(s, w / len(ctx.bars), "波动率预算", vol=vol)
