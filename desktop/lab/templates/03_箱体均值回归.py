PARAMS = {"lookback": 20, "lower": 0.15, "exit": 0.60, "weight": 0.8}


def on_close(ctx):
    n = ctx.params["lookback"]
    for s in ctx.bars:
        x = ctx.history(s, n)
        if len(x) < n or max(x) == min(x):
            continue
        rank = (x[-1] - min(x)) / (max(x) - min(x))
        if rank <= ctx.params["lower"] and s not in ctx.positions:
            ctx.candidate(s, rank=rank)
            ctx.target(s, ctx.params["weight"], "接近箱底", rank=rank)
        elif rank >= ctx.params["exit"] and s in ctx.positions:
            ctx.close(s, "回归箱体上部", rank=rank)
