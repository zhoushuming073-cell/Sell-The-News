PARAMS = {"fast": 10, "slow": 40, "weight": 0.9}


def on_close(ctx):
    a, b = ctx.params["fast"], ctx.params["slow"]
    if not 0 < a < b:
        raise ValueError("快线必须短于慢线")
    for s in ctx.bars:
        prices = ctx.history(s, b)
        if len(prices) < b:
            continue
        fast = sum(prices[-a:]) / a
        slow = sum(prices) / b
        if fast > slow and s not in ctx.positions:
            ctx.candidate(s, fast=fast, slow=slow)
            ctx.target(s, ctx.params["weight"], "快线上穿", fast=fast, slow=slow)
        elif fast <= slow and s in ctx.positions:
            ctx.close(s, "快线下穿", fast=fast, slow=slow)
