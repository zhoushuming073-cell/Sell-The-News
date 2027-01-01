from common import now, stamp, ticker, encode
import memory
from urllib.parse import urlparse
import datetime as dt
from uuid import uuid4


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
    available = max(published, now())
    with store.db:
        store.put(
            "edge",
            a,
            b,
            start,
            published,
            available,
            source,
            encode(dict(data,version=uuid4().hex)),
            data,
        )
        # Keep an append-only relationship projection for Agent memory.  The
        # legacy ``edge`` record remains the source used by existing industry
        # calculations, while this link is directly queryable at a PIT cutoff.
        memory.add_link(
            store,
            src_type="symbol",
            src_key=a,
            relation="supplier_of",
            dst_type="symbol",
            dst_key=b,
            available_at=available,
            valid_from=start,
            valid_to=end or None,
            source=source,
            confidence={"verified": 1.0, "inferred": 0.7, "pending": 0.3}[status],
        )


def remembered_graph(store, at, focus=None):
    """Return the PIT relationship projection used by Agent context.

    ``edge`` records remain available for the existing industry panel.  This
    helper reads ``memory_link`` so callers can inspect the same relationship
    history without exposing links that were unavailable at ``at``.
    """
    rows = memory.links(store, entity_key=focus, as_of=at, limit=1000) if focus else store.db.execute(
        "SELECT * FROM memory_link WHERE available_at<=? ORDER BY available_at DESC,id DESC",
        (stamp(at),),
    ).fetchall()
    rows = [dict(r) for r in rows]
    return [r for r in rows if r.get("relation") == "supplier_of"]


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
