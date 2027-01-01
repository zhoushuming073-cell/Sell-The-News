// Constant source text. The UI passes values via the versioned parameter/config snapshots,
// so user-provided fields are never interpolated into executable Python.
// The static optional variant adds V7's exclusive and continuation filters.
// Keep the four original plans byte-for-byte stable for existing presets.
function makeChannelTemplate(v7: boolean) {
  const strictFilter = `        # V7 双高分只在当天原版 V1.9 提示上追加严格门槛。
        if p["strict19"] and min(p["shape_min"], p["entry_min"]) >= 70:
            ok19 = ok19 and r["v19_signal"]
`
  const extraFilters = `        # 同轮跟踪须有当日提示，且两版当天都没有首发。
        if p["source"] == "follow":
            if use18 or use19:
                continue
            use18, use19 = ok18, ok19
`
  return `"""通道选股 · Sell the News

仅在收盘事件读取当天已锁定的信号。原版预设使用全样本的首发标记。
改过分数线时，从回测起点重新划分每轮首次信号，间隔按交易日计算。
"""
from datetime import date

PARAMS = {
    "source": "1.8",      # 1.8 / 1.9 / both / either${v7 ? ' / split / follow' : ''}
    "direction": "all",   # all / up / down / range
    "v18_min": 50,
    "shape_min": 70,
    "entry_min": 70,
    "strict19": False,
    "use_beta": False,
    "min_beta": 2.0,
    "first_only": True,
    "rank_by": "model",   # model / shape / entry / liquidity
    "weights": "slots",   # slots / cash / score
    "daily_pct": 100,
    "scan": "day",        # day / week / month
    "skip_mid": True,
    "take_mid": True,
}


def on_close(ctx):
    cfg, p = ctx.config, ctx.params
    if not cfg.get("signals") or not cfg.get("dayProtection"):
        raise ValueError("请开启通道信号与开仓日保护")
    if cfg["frequency"] != "day" or cfg["execution"] != "open":
        raise ValueError("请保持每日回调、次开成交。用 scan 选择筛选频率")
    if (p["source"] not in ("1.8", "1.9", "both", "either"${v7 ? ', "split", "follow"' : ''})
        or p["direction"] not in ("all", "up", "down", "range")
        or p["weights"] not in ("slots", "cash", "score")
        or p["rank_by"] not in ("model", "shape", "entry", "liquidity")
        or p["scan"] not in ("day", "week", "month")):
        raise ValueError("选股方式、方向、仓位、排序或频率不在可用范围")
    if not 0 < p["daily_pct"] <= 100 or any(
        not 0 <= p[k] <= 100 for k in ("v18_min", "shape_min", "entry_min")
    ):
        raise ValueError("请检查每日资金比例和评分范围")

    today = date.fromisoformat(ctx.date)
    key = {"day": ctx.date, "week": today.isocalendar()[:2], "month": ctx.date[:7]}[p["scan"]]
    due = ctx.state.get("last_scan") != key
    ctx.state["last_scan"] = key
    t = ctx.state["session"] = ctx.state.get("session", -1) + 1
    seen = ctx.state.setdefault("seen", {})

    # 信号轮次始终按交易日滚动，不能因为持有、休市或没有空位而重置。
    def include(symbol, version, passed, original, first):
        if not passed:
            return False
        if not p["first_only"]${v7 ? ' and p["source"] != "follow"' : ''}:
            return True
        if original:
            return first
        key = (symbol, ctx.signals[symbol].get("asset_id"), version)
        prev = seen.get(key)
        seen[key] = t
        return prev is None or t - prev > 3

    original18 = p["v18_min"] == 50
    original19 = not p["strict19"] and p["shape_min"] == 70 and p["entry_min"] == 70
    picks = []
    for s, r in ctx.signals.items():
        a, b, c = r["v18_quality"], r["v19_shape"], r["v19_entry"]
        a = 100 * a if a is not None else None
        ok18 = r["v18_signal"] if original18 else (
            r["v18_pass"] and a is not None and a >= p["v18_min"]
        )
        ok19 = r["v19_signal"] if original19 else (
            b is not None and c is not None and r["v0_close_pos"] is not None
            and r["v0_close_pos"] < 0.5
            and ((b > p["shape_min"] and c > p["entry_min"]) if p["strict19"] else
                 (b >= p["shape_min"] and c >= p["entry_min"]))
        )
${v7 ? strictFilter : ''}        use18 = include(s, "1.8", ok18, original18, r["v18_first"])
        use19 = include(s, "1.9", ok19, original19, r["v19_first"])
        if not due or s in ctx.positions or s not in ctx.bars or ctx.bars[s].volume <= 0:
            continue
        if p["direction"] not in ("all", r["v0"]):
            continue
        if p["use_beta"] and (r.get("beta") is None or r["beta"] <= p["min_beta"]):
            continue
${v7 ? extraFilters : ''}        if not {"1.8": use18, "1.9": use19, "both": use18 and use19,
${v7 ? '                "split": bool(use18) != bool(use19), "follow": use18 or use19,\n' : ''}                "either": use18 or use19}[p["source"]]:
            continue

        # 双模型同日选中只开一笔，以 1.9 的 V0 轨道管理，1.8 单独选中沿用其原交易线。
        version = "1.9" if use19 and p["source"] != "1.8" else "1.8"
        score = a if version == "1.8" else min(b, c)
        if p["source"] == "both":
            score = min(score, a)
        elif p["source"] ${v7 ? 'in ("either", "follow")' : '== "either"'} and use18:
            score = max(score, a)
        turnover = ctx.bars[s].close * ctx.bars[s].volume
        rank = {"shape": b, "entry": c, "model": score, "liquidity": turnover}[p["rank_by"]]
        # 缺少对应分数时排在所有已有分数之后。
        picks.append((rank if rank is not None else -1, s, version, score))

    if not due or not picks or ctx.equity <= 0:
        return
    slots = max(0, cfg["maxNames"] - len(ctx.positions))
    picks.sort(key=lambda x: (-x[0], x[1]))
    for i, (rank, s, version, score) in enumerate(picks):
        ctx.candidate(s, rank=i + 1, score=score, channel=version, selected=i < slots)
    picks = picks[:slots]
    if not picks:
        return

    # 不提前花未成交的卖出款或应收股息，不使用下一交易日的价格决定股数。
    invested = max(0, ctx.equity - ctx.cash - ctx.receivable)
    available = min(ctx.cash / ctx.equity, cfg["maxGross"] - invested / ctx.equity,
                    p["daily_pct"] / 100)
    if available <= 0:
        return
    total = sum(row[3] for row in picks)
    for rank, s, version, score in picks:
        weight = available / len(picks)
        if p["weights"] == "slots":
            weight = min(weight, cfg["maxGross"] / cfg["maxNames"])
        elif p["weights"] == "score" and total > 0:
            weight = available * score / total
        if weight > 0:
            ctx.channel_entry(s, min(cfg["maxWeight"], weight), version=version,
                              skip_mid=p["skip_mid"], take_mid=p["take_mid"],
                              reason="通道入场 " + version, score=score)
`
}

export const channelTemplate = makeChannelTemplate(false)
export const filteredChannelTemplate = makeChannelTemplate(true)
export const isChannelTemplate = (source?: string) =>
  source === channelTemplate || source === filteredChannelTemplate

export const rotationTemplate = `"""日线动量轮动。仅使用决策日及之前的收盘价，调仓信号在下一交易日开盘成交。"""
PARAMS = {"lookback": 20, "minimum_pct": 0}


def on_close(ctx):
    n = ctx.params["lookback"]
    if not isinstance(n, int) or not 1 <= n <= 511:
        raise ValueError("回看期需为 1–511 个交易日")
    scores = {}
    for s, bar in ctx.bars.items():
        history = ctx.history(s, n + 1)
        if bar.volume > 0 and len(history) == n + 1 and history[0] > 0:
            score = 100 * (history[-1] / history[0] - 1)
            if score >= ctx.params["minimum_pct"]:
                scores[s] = score
    ranked = sorted(scores, key=lambda s: (-scores[s], s))[:ctx.config["maxNames"]]
    for s in ctx.positions:
        if s not in ranked:
            ctx.close(s, "离开排名")
    for s in ranked:
        weight = min(ctx.config["maxWeight"], ctx.config["maxGross"] / len(ranked))
        ctx.candidate(s, momentum=scores[s])
        ctx.target(s, weight, "动量等权", momentum=scores[s])
`
