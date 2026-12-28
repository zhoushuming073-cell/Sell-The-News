PARAMS = {"weight": 0.95}


def on_close(ctx):
    if "SPY" in ctx.bars and "SPY" not in ctx.positions:
        ctx.target("SPY", ctx.params["weight"], "首次建仓")
