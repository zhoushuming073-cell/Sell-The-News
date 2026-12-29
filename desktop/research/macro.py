import re, math
from common import next_day, encode

SERIES = ("CPIAUCSL", "PCEPI", "FEDFUNDS", "DGS10", "UNRATE", "GDP", "VIXCLS")


def save_series(store, s, frame):
    if frame.empty or len(frame) >= 100000:
        raise ValueError("空序列或可能分页截断")
    with store.db:
        for row in frame.itertuples():
            d = row.date.date().isoformat()
            release = row.realtime_start.date().isoformat()
            val = float(row.value) if math.isfinite(row.value) else None
            data = dict(date=d, vintage=release, value=val)
            store.put(
                "macro",
                s,
                d,
                d,
                release,
                next_day(release),
                "https://alfred.stlouisfed.org/series?seid=" + s,
                encode(data),
                data,
            )


def sync(store, p):
    from fredapi import Fred
    import sys

    key = p.get("key", "").strip()
    if not key and sys.platform == "darwin":
        from keyring.backends.macOS import Keyring

        key = Keyring().get_password("com.sellthenews.desktop.research", "fred") or ""
    if not re.fullmatch("[a-z0-9]{32}", key):
        raise ValueError("请填写有效的 32 位 FRED API Key")
    api = Fred(api_key=key)
    saved = []
    for s in SERIES:
        try:
            frame = api.get_series_all_releases(s)
            save_series(store, s, frame)
        except Exception:
            raise ValueError(
                f"{s} 获取失败，检查密钥、网络和服务状态。已更新 {len(saved)} 个序列。"
            ) from None
        saved.append(s)
        if len(saved) == 1 and p.get("remember"):
            if sys.platform != "darwin":
                raise ValueError("仅 macOS 支持钥匙串")
            from keyring.backends.macOS import Keyring

            Keyring().set_password("com.sellthenews.desktop.research", "fred", key)
    return dict(saved=len(saved))


def panel(store, at):
    out = {}
    for s in SERIES:
        rows = sorted(store.read("macro", at, s), key=lambda x: x["period"])
        out[s] = [r["data"] for r in rows[-360:]]
    return out


def preview(store):
    """Current revised CSV only. Never insert these observations into ALFRED history."""
    import datetime as dt, csv, io, urllib.request
    from common import now

    saved, issues = 0, []
    for s in SERIES:
        url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=" + s
        try:
            with urllib.request.urlopen(url, timeout=22) as response:
                text = response.read(4000000).decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(text)))
            t = now()
            observations = []
            for row in rows[-360:]:
                d = dt.date.fromisoformat(row.get("observation_date") or row["DATE"])
                value = float(row[s]) if row[s] not in ("", ".") else None
                observations.append(dict(date=str(d), value=value, vintage=t[:10]))
            if not observations:
                raise ValueError()
            with store.db:
                store.put(
                    "preview",
                    s,
                    "current",
                    observations[-1]["date"],
                    None,
                    t,
                    url,
                    text,
                    observations,
                )
            saved += 1
        except Exception:
            issues.append(s + " 预览不可用")
    if not saved:
        raise ValueError("FRED 公共 CSV 暂时不可用，请检查网络")
    return dict(saved=saved, issues=issues)
