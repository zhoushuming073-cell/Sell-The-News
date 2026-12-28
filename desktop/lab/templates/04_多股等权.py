PARAMS = {"invest": 0.9}


def on_close(ctx):
    if not ctx.bars:
        return
    for s in sorted(ctx.bars):
        ctx.target(s, ctx.params["invest"] / len(ctx.bars), "等权调仓")
