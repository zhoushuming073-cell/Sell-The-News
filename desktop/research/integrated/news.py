"""Ticker-specific event adapter. All time cutoffs are instants, never trading dates."""

import datetime as dt
import json
import math
import urllib.parse
import urllib.request
from http.client import HTTPException

if __package__:
    from .common import digest, encode, now, stamp, ticker
else:
    from common import digest, encode, now, stamp, ticker

DIRECTIONS = {
    "利好": 1,
    "正面": 1,
    "看涨": 1,
    "中性": 0,
    "看跌": -1,
    "负面": -1,
    "利空": -1,
    "positive": 1,
    "neutral": 0,
    "negative": -1,
}


def event(row):
    """Normalize external model output. Caller is responsible for matching the security."""
    if not isinstance(row, dict):
        raise ValueError("新闻输入必须是对象")  # noqa: TRY004 - public worker validation
    try:
        title, source = row["headline"].strip(), row["source"].strip()
        published = stamp(row["published"])
        available = max(published, stamp(row["available"]))
        score, confidence = row["score"], row["confidence"]
        if (
            not 0 < len(title) <= 500
            or not 0 < len(source) <= 512
            or type(score) not in (int, float)
            or not -1 <= score <= 1
            or type(confidence) not in (int, float)
            or not 0 <= confidence <= 1
        ):
            raise ValueError
        return {
            "headline": title,
            "source": source,
            "published": published,
            "available": available,
            "score": score,
            "confidence": confidence,
        }
    except (KeyError, AttributeError, TypeError, ValueError):
        raise ValueError(
            "新闻需含标题、来源、发布时间、可用时间、方向分数 [-1,1] 和可信度 [0,1]"
        ) from None


def aggregate(events, at):
    """Pure input for independent clients. Duplicate headlines share one vote."""
    at = stamp(at)
    unique = {}
    for item in events:
        row = event(item)
        if row["available"] > at or row["confidence"] <= 0:
            continue
        age = (
            dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(row["published"])
        ).total_seconds() / 3600
        if age > 72:
            continue
        key = " ".join(row["headline"].casefold().split())
        if key not in unique or row["available"] > unique[key][0]["available"]:
            unique[key] = (row, row["confidence"] * math.exp2(-age / 12))
    samples = sorted(unique.values(), key=lambda x: x[0]["available"], reverse=True)[
        :100
    ]
    weight = sum(w for _, w in samples)
    return {
        "score": sum(r["score"] * w for r, w in samples) / weight if weight else None,
        "confidence": min(1.0, weight),
        "available": samples[0][0]["available"] if samples else None,
        "detail": f"72 小时内 {len(samples)} 条去重事件 · 半衰期 12 小时"
        if weight
        else "缺少近期可识别的个股新闻",
        "events": [r for r, _ in samples],
    }


def factor(store, symbol, at):
    events = [r["data"] for r in store.read("news", at, symbol)]
    for row in store.read("ai", at, symbol):
        if row["data"].get("filing") or not row["published"]:
            continue
        result = row["data"]["inference"]
        direction = DIRECTIONS.get(result["方向"].strip().lower())
        title = result["事件摘要"].strip()
        if direction is not None and title and title != "未知":
            events.append(
                {
                    "headline": title,
                    "source": row["source"][:512],
                    "published": row["published"],
                    "available": row["available"],
                    "score": direction,
                    "confidence": result["置信度"],
                }
            )
    return aggregate(events, at)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("新闻服务不允许重定向")


def fetch(symbol, key):
    """Alpha Vantage NEWS_SENTIMENT. Never log the query or persist the API key."""
    if not key or not key.isalnum() or len(key) > 128:
        raise ValueError("请填写有效的 Alpha Vantage Key")
    query = urllib.parse.urlencode(
        {
            "function": "NEWS_SENTIMENT",
            "tickers": symbol,
            "sort": "LATEST",
            "limit": 50,
            "apikey": key,
        }
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(
            "https://www.alphavantage.co/query?" + query, timeout=15
        ) as r:
            feed = json.loads(r.read(3000000))["feed"]
        received = now()
        items = []
        for article in feed:
            for label in article.get("ticker_sentiment", []):
                if label.get("ticker") != symbol:
                    continue
                published = dt.datetime.strptime(
                    article["time_published"], "%Y%m%dT%H%M%S"
                ).replace(tzinfo=dt.UTC)
                items.append(
                    event(
                        {
                            "headline": article["title"],
                            "source": article["url"],
                            "published": published.isoformat(),
                            "available": received,
                            "score": float(label["ticker_sentiment_score"]),
                            "confidence": float(label["relevance_score"]),
                        }
                    )
                )
        return items
    except (
        HTTPException,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
    ):
        raise ValueError("未取得个股新闻，请检查网络、Key、配额和上游字段") from None


def run(store, p, at):
    symbol = ticker(p["symbol"])
    action = p.get("action", "read")
    if action == "read":
        return factor(store, symbol, at)
    if p.get("at") or action not in ("sync", "import"):
        raise ValueError("仅在最新时点同步或导入新闻")
    rows = (
        fetch(symbol, p.get("key", "").strip()) if action == "sync" else p.get("events")
    )
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("需要 1–500 条匹配该代码的新闻")
    received = now()
    with store.db:
        for raw in rows:
            row = event(raw)
            if row["available"] > received:
                raise ValueError("不能导入未来新闻")
            row["available"] = received
            ref = digest(encode([row[k] for k in ("source", "headline", "published")]))
            prior = store.db.execute(
                "SELECT payload FROM records WHERE kind='news' AND symbol=? AND ref=? ORDER BY id DESC LIMIT 1",
                (symbol, ref),
            ).fetchone()
            if prior and dict(json.loads(prior[0]), available=received) == row:
                continue
            store.put(
                "news",
                symbol,
                ref,
                row["published"][:10],
                row["published"],
                received,
                row["source"],
                encode(row),
                row,
            )
    return factor(store, symbol, received)
