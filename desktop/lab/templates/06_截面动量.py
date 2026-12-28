PARAMS = {"lookback": 20, "count": 5, "min_dollar": 50000000}


def on_close(ctx):
    n = ctx.params["lookback"]
    scores = {}
    for s, bar in ctx.bars.items():
        if bar.close * bar.volume < ctx.params["min_dollar"]:
            continue
        x = ctx.history(s, n + 1)
        if len(x) == n + 1:
            scores[s] = x[-1] / x[0] - 1
    top = sorted(scores, key=lambda s: (-scores[s], s))[: ctx.params["count"]]
    for s in ctx.positions:
        if s not in top:
            ctx.close(s, "离开排名")
    for s in top:
        ctx.candidate(s, momentum=scores[s])
        ctx.target(s, 0.9 / len(top), "动量入选", momentum=scores[s])
