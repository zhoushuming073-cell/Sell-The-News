from common import now, stamp, ticker, encode
from urllib.parse import urlparse
import datetime as dt


def add(store, p):
    a, b = ticker(p["supplier"]), ticker(p["customer"])
    if a == b:
        raise ValueError("供应商与客户必须不同")
    source = p["source"].strip()
    if (
        urlparse(source).scheme != "https"
        or not urlparse(source).hostname
        or not p["evidence"].strip()
    ):
        raise ValueError("需要 HTTPS 来源和原文证据")
    status = p["status"]
    if status not in ("verified", "pending", "inferred"):
        raise ValueError("未知关系类型")
    start = dt.date.fromisoformat(p["start"]).isoformat()
    end = p.get("end", "")
    if end and dt.date.fromisoformat(end).isoformat() <= start:
        raise ValueError("结束日需晚于起始日")
    data = dict(
        supplier=a,
        customer=b,
        start=start,
        end=end,
        status=status,
        evidence=p["evidence"].strip(),
    )
    published = stamp(p["published"])
    # Newly entered or verified links cannot retroactively appear in a replay.
    with store.db:
        store.put(
            "edge",
            a,
            b,
            start,
            published,
            max(published, now()),
            source,
            encode(data),
            data,
        )


def graph(store, at, focus):
    import networkx as nx

    rows = store.read("edge", at)
    g = nx.DiGraph()
    for r in rows:
        d = r["data"]
        if (
            d["status"] == "verified"
            and stamp(d["start"]) <= at
            and (not d["end"] or at < stamp(d["end"]))
        ):
            g.add_edge(d["supplier"], d["customer"])
    distance = (
        dict(nx.single_source_shortest_path_length(g.to_undirected(), focus))
        if focus in g
        else {}
    )
    degree = nx.degree_centrality(g)
    nodes = [
        dict(
            name=n,
            degree=degree[n],
            up=g.in_degree(n),
            down=g.out_degree(n),
            hops=distance.get(n),
        )
        for n in g
    ]
    return dict(
        edges=rows,
        nodes=sorted(nodes, key=lambda r: -r["degree"]),
        links=[dict(source=a, target=b) for a, b in g.edges],
    )
