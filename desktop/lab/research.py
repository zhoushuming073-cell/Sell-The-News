"""Pre-declared trials. Walk-forward dependencies are resolved only from completed earlier blocks."""

from datetime import date, timedelta
from calendar import monthrange
from random import Random
from math import isfinite, prod
from uuid import uuid4

import json
from settings import validate


def add_months(day, months):
    y, m = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(y, m + 1, min(day.day, monthrange(y, m + 1)[1]))


def windows(cfg, spec):
    first = date.fromisoformat(cfg["start"])
    end = date.fromisoformat(cfg["end"])
    a, b, c = (int(spec[k]) for k in ("train", "validation", "test"))
    if min(a, b, c) < 1:
        raise ValueError("窗口必须为正整数月")
    offset = 0
    while True:
        edges = [add_months(first, offset + i) for i in (0, a, a + b, a + b + c)]
        if edges[-1] - timedelta(days=1) > end:
            break
        yield [
            (d.isoformat(), (e - timedelta(days=1)).isoformat())
            for d, e in zip(edges, edges[1:])
        ]
        offset += c


def plan(base, spec):
    if not isinstance(spec, dict):
        raise ValueError("实验配置必须是对象")
    cfg = validate(base["config"])
    kind = spec["kind"]
    axes = {}
    if kind == "路径敏感性":
        if not cfg["stopLoss"] or not cfg["takeProfit"]:
            raise ValueError("请先在回测配置里设置非零的止盈与止损")
        axes = {"path": ["conservative", "optimistic"]}
    elif kind == "成本压力":
        if "fees" not in spec or "slips" not in spec:
            raise ValueError("成本压力需要手续费和滑点候选值")
        axes = {"feeBps": spec["fees"], "slipBps": spec["slips"]}
    elif kind == "因子消融":
        key = spec["factor"]
        if type(cfg["params"].get(key)) != bool:
            raise ValueError("需要布尔型因子参数")
        axes = {key: [True, False]}
    elif kind in ("网格搜索", "随机搜索", "Walk-forward"):
        axes = spec.get("axes")
        if not isinstance(axes, dict):
            raise ValueError("参数搜索需要候选轴对象")
        if not 1 <= len(axes) <= 2 or set(axes) - set(cfg["params"]):
            raise ValueError("请选择一至两个策略参数")
    else:
        raise ValueError("实验类型错误")
    for k, values in axes.items():
        if not isinstance(values, list) or not values or len(values) > 512:
            raise ValueError(k + " 需要 1–512 个候选值")
        if kind not in ("路径敏感性", "因子消融"):
            for v in values:
                if type(v) not in (float, int) or not isfinite(v):
                    raise ValueError(k + " 需要有限数字")
        if len(set(values)) != len(values):
            raise ValueError(k + " 候选值重复")
    n = prod(map(len, axes.values()))
    if kind == "随机搜索":
        if type(spec.get("seed")) is not int:
            raise ValueError("随机搜索必须提供整数随机种子")
        count = spec.get("count")
        if type(count) is not int:
            raise ValueError("抽样次数须为整数")
        if not 1 <= count <= min(n, 128):
            raise ValueError("抽样次数超出可用组合或 128 上限")
        indices = Random(spec["seed"]).sample(range(n), count)
    else:
        if n > 128:
            raise ValueError("一次最多 128 个任务")
        indices = range(n)
    grid = []
    for index in indices:
        row = {}
        for k, vs in reversed(list(axes.items())):
            index, j = divmod(index, len(vs))
            row[k] = vs[j]
        grid.append(row)
    group = uuid4().hex
    out = []

    def add(row, stage="实验", fold=0, bounds=None, rank=0, required=0):
        if len(out) >= 128:
            raise ValueError("总任务上限 128，请减少候选值或折数")
        config = {**cfg}
        if kind in ("路径敏感性", "成本压力"):
            config.update(row)
        else:
            config["params"] = {**cfg["params"], **row}
        if bounds:
            config.update(start=bounds[0], end=bounds[1])
        study = dict(
            kind=kind,
            axes=list(axes),
            values=row,
            stage=stage,
            fold=fold,
            rank=rank,
            required=required,
            trial=len(out) + 1,
            seed=spec.get("seed") if kind == "随机搜索" else None,
        )
        out.append(
            dict(
                **{k: base[k] for k in ("id", "version")},
                group=group,
                study=study,
                name=f"{base['name']} · {kind} {fold or ''}{stage} #{len(out) + 1}",
                config=validate(config),
            )
        )

    if kind != "Walk-forward":
        for row in grid:
            add(row)
    else:
        shortlist = min(2, n)
        for i, (train, valid, test) in enumerate(windows(cfg, spec), 1):
            for row in grid:
                add(row, "训练", i, train)
            for rank in range(shortlist):
                add({}, "验证", i, valid, rank, n)
            add({}, "样本外", i, test, 0, shortlist)
        if not out:
            raise ValueError("回测区间不足一个完整窗口，请调整月数或日期")
    return out


def resolve(run, runs):
    study = run["study"]
    stage = study["stage"]
    prev = "训练" if stage == "验证" else "验证"
    parents = [
        r
        for r in runs
        if r.get("group") == run["group"]
        and r["study"]["fold"] == study["fold"]
        and r["study"]["stage"] == prev
    ]
    if len(parents) != study["required"] or any(r["status"] != "完成" for r in parents):
        raise ValueError("依赖实验未完整成功，禁止跳过失败组合继续选参")
    if (
        len(
            {
                (
                    r["engine"],
                    r["fingerprint"],
                    r["digest"],
                    json.dumps(
                        {k: v for k, v in r["config"].items() if k != "params"},
                        sort_keys=True,
                    ),
                )
                for r in parents
            }
        )
        != 1
    ):
        raise ValueError("上游条件不同，禁止排名")
    if any(
        r["config"]["end"] >= run["config"]["start"]
        or r["digest"] != run["digest"]
        or r["fingerprint"] != run["fingerprint"]
        for r in parents
    ):
        raise ValueError("样本时间、代码或数据版本不一致")
    winner = sorted(
        parents, key=lambda r: (-r["metrics"]["total"], r["study"]["trial"])
    )[study["rank"]]
    run["config"]["params"] = winner["config"]["params"]
    # Keep the selection universe in the audit trail. Selecting the best of
    # many trials is a source of optimistic bias even when the dependency
    # boundaries are valid, so downstream review can see the multiplicity.
    study.update(
        values=winner["study"]["values"],
        parent=winner["id"],
        selectedFrom=len(parents),
        selectionMetric="total",
    )
    return run
