"""Daily research configuration shared by the queue and LEAN adapter."""

from datetime import date
from math import isfinite
from typing import NamedTuple


class Bar(NamedTuple):
    open: float
    high: float
    low: float
    close: float
    volume: int


DEFAULT = dict(
    capital=100000,
    symbols=["SPY"],
    benchmark="SPY",
    mode="raw",
    feeFixed=0.0,
    feeShare=0.0,
    feeMin=0.0,
    feeCap=0.0,
    feeBps=0.0,
    slipBps=0.0,
    maxNames=10,
    maxWeight=1.0,
    maxGross=1.0,
    fractional=False,
    dividend="payable",
    stopLoss=0.0,
    takeProfit=0.0,
    maxDays=0,
    frequency="day",
    execution="open",
    path="conservative",
    start="2022-01-01",
    end="2025-12-31",
    intraday=False,
    # Opt-in. Old snapshots must keep the legacy next-session protection timing.
    signals=False,
    signalSource="watch",
    dayProtection=False,
    market=False,
    params={},
)


def validate(config):
    if not isinstance(config, dict):
        raise ValueError("回测配置必须是对象")
    c = {**DEFAULT, **config}
    if set(config) - set(DEFAULT):
        raise ValueError("存在未识别的引擎参数")
    if date.fromisoformat(c["start"]) > date.fromisoformat(c["end"]):
        raise ValueError("日期倒置")
    if type(c["benchmark"]) is not str or not c["benchmark"].strip():
        raise ValueError("基准代码无效")
    if type(c["symbols"]) is not list:
        raise ValueError("股票池必须是数组")
    if not c["symbols"] and not c["market"]:
        raise ValueError("请指定股票池")
    if any(type(s) is not str or not s.strip() for s in c["symbols"]):
        raise ValueError("股票代码无效")
    if len(c["symbols"]) > 512:
        raise ValueError("股票池最多支持 512 个代码")
    if type(c["market"]) is not bool or type(c["fractional"]) is not bool:
        raise ValueError("市场范围与碎股开关必须为布尔值")
    if any(type(c[k]) is not bool for k in ("signals", "dayProtection")):
        raise ValueError("信号和首日保护开关必须为布尔值")
    if (c["signals"] or c["dayProtection"]) and (
        c["mode"] != "raw" or c["execution"] != "open"
    ):
        raise ValueError("信号和首日保护需要原始日线、次日开盘委托")
    if c["signalSource"] not in ("watch", "market"):
        raise ValueError("信号来源无效")
    if c["signals"] and c["market"] and c["signalSource"] != "market":
        raise ValueError("请在信号字典中选择有覆盖的股票池")
    if c["signals"] and c["market"] and c["symbols"]:
        raise ValueError("全量动态池请留空指定代码")
    if c["signals"] and len(c["symbols"]) != len(set(c["symbols"])):
        raise ValueError("信号股票池不得重复")
    if type(c["params"]) is not dict:
        raise ValueError("策略参数必须是对象")
    for k in (
        "capital",
        "feeFixed",
        "feeShare",
        "feeMin",
        "feeCap",
        "feeBps",
        "slipBps",
        "maxWeight",
        "maxGross",
        "maxDays",
        "maxNames",
        "stopLoss",
        "takeProfit",
    ):
        if type(c[k]) not in (int, float) or not isfinite(c[k]) or c[k] < 0:
            raise ValueError("无效参数 " + k)
    if (
        c["capital"] <= 0
        or not 0 < c["maxWeight"] <= 1
        or not 0 < c["maxGross"] <= 1
        or c["stopLoss"] >= 1
        or c["slipBps"] >= 10000
        or c["feeCap"] > 100
    ):
        raise ValueError("请检查资金、仓位、滑点、止损参数")
    if c["maxNames"] < 1 or any(type(c[k]) != int for k in ("maxNames", "maxDays")):
        raise ValueError("持仓数与天数须为整数")
    if (
        c["dividend"] not in ("ex", "payable")
        or c["frequency"] not in ("day", "week", "month")
        or c["execution"] not in ("open", "close")
        or c["path"] not in ("conservative", "optimistic")
        or c["mode"] not in ("raw", "split", "all")
    ):
        raise ValueError("无效回测口径")
    if not c["benchmark"] or (not c["market"] and not c["symbols"]):
        raise ValueError("请指定股票池与基准")
    if type(c["intraday"]) != bool or (
        c["intraday"] and (c["market"] or c["mode"] != "raw" or len(c["symbols"]) > 32)
    ):
        raise ValueError("5 分钟研究需要未复权、指定股票池，最多 32 个代码")
    return c
