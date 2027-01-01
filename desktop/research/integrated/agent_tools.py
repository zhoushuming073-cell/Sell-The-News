"""Bounded desktop tools. Model outputs can route data but cannot name code or paths."""

import datetime as dt
import re
from itertools import zip_longest

import agent
import ai_router
import analyst
import chat_planner
import evidence_desk
import headlines
import pulse
import triage
from common import NY, digest, encode, now, stamp
from memory_security import sanitize_for_context

SECTIONS = {"财务": 1, "指引": 2, "预期": 3, "风险": 4, "宏观": 5, "供应链": 6}
ROLES = {"初筛": "初筛", "研判": "研究问答", "反证": "独立反证"}
PAGES = chat_planner.PAGES
READ = ("新闻", *SECTIONS, "记忆", "复盘", "市场简报", "运行", "分工", "偏好")
WRITE = {
    "标题快译设置": ("enabled", "scope", "tier"),
    "分工设置": ("values",),
    "记住": ("text",),
    "忘记": ("text",),
    "更新档案": (),
    "写笔记": ("text",),
}
ARGS = {
    **dict.fromkeys((*READ, *ROLES), ()),
    **WRITE,
    "打开": ("page",),
    "澄清": ("text",),
}
PER_STOCK = (*SECTIONS, "记忆", "复盘", "更新档案", "写笔记")
MAX_STOCKS = 4
MAX_SCREEN = 8


def catalog():
    return {
        "version": 1,
        "maxSteps": 10,
        "days": [1, 7, 30, 90],
        "pages": list(PAGES),
        "roles": list(ai_router.DEFAULTS),
        "tools": [
            {
                "tool": name,
                "args": list(keys),
                "confirm": name in WRITE,
                "model": ROLES.get(name),
            }
            for name, keys in ARGS.items()
        ],
    }


def check_step(raw):
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("tool"), str)
        or raw["tool"] not in ARGS
        or set(raw) - {"tool", "tier", "args"}
    ):
        raise ValueError("指令包含尚未开放的工具")
    name = raw["tool"]
    args = raw.get("args", {})
    if not isinstance(args, dict) or set(args) - set(ARGS[name]):
        raise ValueError(f"{name}的参数无效")
    if name in ("澄清", "写笔记", "记住", "忘记") and (
        not isinstance(args.get("text"), str) or not args["text"].strip()
    ):
        raise ValueError("请提供具体内容")
    if name == "打开" and args.get("page") not in PAGES:
        raise ValueError("这个页面还未接入")
    step = {"tool": name, "state": "pending", "_args": args}
    if "tier" in raw and raw["tier"] is not None:
        if raw["tier"] not in ("2B", "9B") or name not in ROLES:
            raise ValueError("请为模型任务指定 2B 或 9B")
        step["tier"] = raw["tier"]
    return step


def preferences(s):
    return [
        row[0]
        for row in s.db.execute("SELECT text FROM desk_preference ORDER BY id DESC")
    ]


def headline_text(h):
    return " · ".join(
        (
            "开启" if h["enabled"] else "暂停",
            h["tier"],
            "自选新标题" if h["scope"] == "watch" else "全部新标题",
        )
    )


def point(t, text, kind="answer", ref=None):
    item = {"text": str(text)[:1800], "kind": kind}
    if ref is not None:
        item["ref"] = ref
    t["points"].append(item)


def propose(s, e, t, step):

    name = step["tool"]
    args = step["_args"]
    changes = []
    proposal = {}
    if name == "标题快译设置":
        before = headlines.status(e)
        values = {k: args.get(k, before[k]) for k in WRITE[name]}
        if (
            type(values["enabled"]) is not bool
            or values["tier"] not in ("2B", "9B")
            or values["scope"] not in ("all", "watch")
        ):
            raise ValueError("请明确标题快译的模型、范围及开关")
        if any(before[k] != v for k, v in values.items()):
            changes = [
                "标题快译　" + headline_text(before) + " → " + headline_text(values),
                "只处理新入库标题，其他自动解读开关保持原状。",
            ]
            proposal = {"values": values, "revision": before["revision"]}
    elif name == "分工设置":
        before = ai_router.settings(e)
        edits = args.get("values")
        if not isinstance(edits, dict) or not edits:
            raise ValueError("请说明模型要负责的任务")
        values = ai_router.validate_choices({**before["values"], **edits})
        for k, new in edits.items():
            old = before["values"][k]
            if old != new:
                changes.append(f"{k}　{old} → {new}".replace("off", "停用"))
        if changes and not before["enabled"]:
            changes.append("自动解读仍处于暂停状态。")
        proposal = {"values": values, "revision": before["revision"]}
    elif name in ("记住", "忘记"):
        prefs = preferences(s)
        text = args["text"].strip()
        if name == "记住":
            if len(text) > 200 or text not in t["question"] or "[REDACTED]" in text:
                raise ValueError("偏好需是本条指令中的原话，限 200 字，不含密钥")
            if text not in prefs:
                if len(prefs) >= 20:
                    raise ValueError("已保存 20 条偏好，请先移除不再使用的偏好")
                changes = [
                    "保存研究偏好　" + text,
                    "后续规划与研判会参考这条偏好。它不会创建后台任务。",
                ]
        else:
            matches = [v for v in prefs if text in v]
            if text not in prefs and len(matches) != 1:
                raise ValueError("请选中具体一条偏好再移除")
            text = text if text in prefs else matches[0]
            changes = ["移除研究偏好　" + text]
        proposal = {"text": text, "revision": digest(encode(prefs))}
    elif name in ("更新档案", "写笔记"):
        if len(t["_scope"]) != 1:
            raise ValueError("每次仅可修改一家公司的档案，请明确指定股票代码")
        sym = t["_scope"][0]
        proposal = {"symbol": sym}
        if name == "更新档案":
            changes = [f"更新 {sym} 研究档案，按需读取公开披露并保存本次量化快照。"]
        else:
            text = args["text"].strip()
            memo = agent.note(s, sym)
            if text not in t["question"] or "[REDACTED]" in text:
                raise ValueError("请在本条指令中给出要追加的笔记原文")
            value = (memo["text"] + "\n" + text).strip()
            if len(value) > 1500:
                raise ValueError("追加后笔记超过 1500 字，请在公司档案中编辑")
            changes = [f"追加到 {sym} 的研究笔记　{text}"]
            proposal.update(text=value, revision=digest(encode(memo)))
    if not changes:
        point(t, "当前设置已符合要求，无需改动。")
        return "设置未变"
    t.update(state="confirm", changes=changes, _proposal=proposal)
    return "等待确认"


def apply(s, e, t, step, files):
    import desk

    name = step["tool"]
    p = t["_proposal"]
    if name == "标题快译设置":
        h = headlines.save(e, p["values"], p["revision"])
        result = "标题快译已更新　" + headline_text(h)
    elif name == "分工设置":
        ai_router.save_settings(e, p["values"], p["revision"])
        result = "模型分工已更新，原有开关保持不变。"
    elif name in ("记住", "忘记"):
        with s.db:
            s.db.execute("BEGIN IMMEDIATE")
            if digest(encode(preferences(s))) != p["revision"]:
                raise ValueError("偏好已变化，请重新发出指令")
            if name == "记住":
                s.db.execute(
                    "INSERT INTO desk_preference(text,at) VALUES(?,?)",
                    (p["text"], now()),
                )
                result = "已在本机记住这条偏好。"
            else:
                s.db.execute("DELETE FROM desk_preference WHERE text=?", (p["text"],))
                result = "已从偏好中移除，本地对话记录保留。"
    elif name == "写笔记":
        agent.run(
            s,
            e,
            {
                "action": "memo",
                "symbol": p["symbol"],
                "text": p["text"],
                "expected": p["revision"],
            },
            files,
        )
        result = p["symbol"] + " 笔记已追加。"
    elif name == "更新档案":
        desk.dispatch(s, e, {"action": "sync", "symbol": p["symbol"]}, files)
        result = p["symbol"] + " 档案同步完成。"
        t["_cut"] = now()
    else:
        raise ValueError("无待确认操作")
    t.pop("_proposal")
    t["state"] = "running"
    point(t, result)
    return result


def source(t, sym, label, text, at="", url=""):
    if not text or not str(text).strip():
        return
    if at:
        try:
            if stamp(str(at)) > t["_cut"]:
                return
        except (ValueError, TypeError):
            return
    clean = sanitize_for_context
    item = {
        "symbol": sym,
        "source": clean(str(label)[:90]),
        "text": clean(str(text).strip()[:400]),
        "at": at or "",
        "url": evidence_desk._url(clean(url)) if isinstance(url, str) else "",
    }
    for row in t["sources"]:
        if row["symbol"] == sym and row["text"] == item["text"]:
            return row["id"]
    item["id"] = len(t["sources"]) + 1
    t["sources"].append(item)
    return item["id"]


def direct_issuer(row, aliases=None):
    sym = row["symbol"]
    title = row["title"]
    return bool(
        headlines._finnhub_targets(title, [sym], aliases)
        or (
            row.get("provider", "").upper() in ("SEC", "EDGAR")
            and not triage.named_targets(title, triage.ALIASES)
        )
    )


def news(t, e):
    events = pulse.chains(
        e, t["_scope"], t["_cut"], t["_days"] if not t["_today"] else 2
    )
    if t["_today"]:

        def local(when):
            return dt.datetime.fromisoformat(when).astimezone(NY).date()

        events = [r for r in events if local(r["published"]) == local(t["_cut"])]
    candidates = {}
    aliases = e.cached("wire:tickers")[1] or {}
    for row in events:
        # Wire tags can cover a basket. Do not assign an article about a
        # different issuer to the first alphabetic member of that basket.
        if not direct_issuer(row, aliases):
            continue
        candidates.setdefault(row["title"], row)
    rows = list(candidates.values())
    if any(x["tool"] == "初筛" for x in t["steps"]):
        rows.sort(
            key=lambda x: (x["type"] != "财报日程", x["weight"], x["seen"]),
            reverse=True,
        )
    t["_news"] = []
    for r in rows[:MAX_SCREEN]:
        text = " · ".join(
            filter(
                None, [r.get("day"), r["type"], r["stage"], r["title"], r["evidence"]]
            )
        )
        ref = source(t, r["symbol"], r["source"], text, r["published"], r["url"])
        if ref:
            t["_news"].append({"title": r["title"], "ref": ref, "symbol": r["symbol"]})
    window = "纽约今天发布" if t["_today"] else f"近 {t['_days']} 天发现"
    result = f"{window} {len(rows)} 个具名标题，选取 {len(t['_news'])} 个"
    if not t["_news"]:
        point(t, result + "。目前本机没有符合条件的新闻。")
    return result


def tier_for(e, step):
    role = ROLES[step["tool"]]
    choice = step.get("tier") or ai_router.choices(e)[role]
    if choice == "off":
        raise ValueError("初筛已停用。可在本次指令中明确指定初筛模型。")
    step["tier"] = ai_router.tier_for(e, role, choice)
    return step["tier"]


def screen(t, e, step):
    rows = t.get("_news", [])
    if not rows:
        t["_focus"] = []
        return "没有可筛选的新闻"
    tier = tier_for(e, step)
    ranked = []

    def classify(batch):
        try:
            with (
                e.inference_lock(),
                ai_router.bind("初筛", tier),
                ai_router.task("初筛", auto=False),
            ):
                return triage.infer(
                    e,
                    [r["title"] for r in batch],
                    ai_router.model_name(e, tier),
                    auto=False,
                )
        except (ValueError, KeyError, TypeError):
            return [{} for _ in batch]

    for start in range(0, len(rows), 4):
        batch = rows[start : start + 4]
        results = classify(batch)
        invalid = [i for i, v in enumerate(results) if not v.get("stage")]
        for k in range(0, len(invalid), 2):
            indices = invalid[k : k + 2]
            retry = classify([batch[i] for i in indices])
            for i, v in zip(indices, retry, strict=True):
                results[i] = v
        for r, res in zip(batch, results, strict=True):
            if not res.get("stage"):
                continue
            need = res.get("need") is True and not ai_router.is_schedule(r["title"])
            rank = (need, res.get("novelty") or 0)
            text = f"{r['symbol']} · {res['kind']} / {res['stage']} · " + (
                "优先核对" if need else "一般跟踪"
            )
            zh = res.get("zh") or ""
            if triage.valid(r["title"], zh):
                text += "　" + zh
            ranked.append((rank, r, text))
    if not ranked:
        raise ValueError("这批初筛结果均未通过字段校验，请换模型或缩小范围")
    if len(ranked) < len(rows):
        point(
            t, f"{len(rows) - len(ranked)} 条初筛未通过校验，未纳入后续研判。", "risk"
        )
    ranked.sort(key=lambda x: x[0], reverse=True)
    for _, r, text in ranked:
        point(t, text, "screen", r["ref"])
    # No generated title or reasoning enters the next tool's evidence.
    t["_rank"] = [r["ref"] for _, r, _ in ranked]
    t["_focus"] = list(dict.fromkeys(r["symbol"] for _, r, _ in ranked))[:MAX_STOCKS]
    return f"有效初筛 {len(ranked)}/{len(rows)}，优先核对 {sum(int(k[0]) for k, _, _ in ranked)} 条"


def round_robin(groups):
    for row in zip_longest(*groups):
        yield from (v for v in row if v is not None)


def research(s, e, t, name, files):
    import desk
    import intelligence
    import memory

    targets = t.get("_focus", t["_scope"])
    if "_focus" in t and not targets:
        return "初筛没有命中公司，未扩大研究范围"
    if len(targets) > MAX_STOCKS:
        raise ValueError("请指定至多 4 家公司，或先初筛自选新闻再研究命中的公司")
    n = len(t["sources"])
    at = t["_cut"]
    empty = []
    for sym in targets:
        before = len(t["sources"])
        if name == "记忆":
            kinds = (
                "agent_note",
                "sec_fundamentals",
                "sec_financial_trend",
                "news_event",
                "agent_snapshot",
            )
            for kind in kinds:
                rows = memory.facts(
                    s,
                    entity_type="symbol",
                    entity_key=sym,
                    fact_type=kind,
                    as_of=at,
                    limit=1,
                )
                if rows:
                    item = intelligence._fact(rows[0], "")
                    source(
                        t,
                        sym,
                        "研究笔记 · 个人假设"
                        if kind == "agent_note"
                        else item["source"],
                        item["text"],
                        item["at"],
                        item["url"],
                    )
            states = memory.states(
                s,
                entity_type="macro",
                entity_key="US",
                state_type="regime",
                as_of=at,
                limit=1,
            )
            import regime
            view = regime.shared_climate(s, at, e)
            if view:
                source(t, sym, "宏观记忆", regime.climate_factor(view)["detail"], view["available"])
            elif states:
                st = states[0]
                factor = (st.get("value") or {}).get("factor") or {}
                source(t, sym, "宏观记忆", factor.get("detail"), st.get("as_of"))
        else:
            if name == "复盘":
                groups = desk.extended(s, e, sym, at, files)["sections"]
                items = list(round_robin([g["items"] for g in groups]))
            else:
                group = evidence_desk.build(s, e, sym, at)["sections"][SECTIONS[name]]
                items = group["items"]
                if name == "财务":
                    interests = t["question"] + " " + " ".join(preferences(s))
                    words = [
                        word
                        for word in (
                            "现金流",
                            "收入",
                            "营收",
                            "利润",
                            "毛利",
                            "库存",
                            "应收",
                            "负债",
                        )
                        if word in interests
                    ]
                    items = sorted(
                        items,
                        key=lambda x: (
                            -sum(
                                w in (str(x.get("title")) + str(x.get("detail")))
                                for w in words
                            )
                        ),
                    )
            for r in items[:5]:
                text = " · ".join(
                    str(x) for x in [r.get("title"), r.get("detail")] if x
                )
                source(t, sym, r.get("source") or name, text, r.get("at"), r.get("url"))
        if len(t["sources"]) == before:
            empty.append(sym)
    detail = "、".join(targets) + f" · 新增 {len(t['sources']) - n} 条资料"
    if empty:
        msg = "、".join(empty) + " 暂无新增" + name + "资料"
        detail += " · " + msg
        point(t, msg + "。", "risk")
    return detail


def issuer_conflict(text, evidence):
    """Reject known issuer names or tickers absent from the cited observation."""

    def names(v):
        # Python Unicode word boundaries join a ticker directly to Chinese
        # text (e.g. AMD在). Normalize those boundaries only for matching.
        separated = re.sub(r"[^\x00-\x7f]+", " ", v)
        found = set(triage.named_targets(separated, triage.ALIASES))
        for sym, words in chat_planner.ALIASES.items():
            if any(not name.isascii() and name in v for name in words.split("|")):
                found.add(sym)
        for firm, translations in triage.ISSUERS.items():
            if re.search(translations, v, re.IGNORECASE):
                found.update(triage.named_targets(firm, triage.ALIASES))
        return found

    allowed = names(evidence["text"]) | {evidence["symbol"]}
    if allowed & {"GOOG", "GOOGL"}:
        allowed.update(("GOOG", "GOOGL"))
    return bool(names(text) - allowed)


def checked_point(item, evidence):
    if item.get("withheld") or item["kind"] not in (
        "answer",
        "risk",
        "next",
        "counter",
        "verify",
    ):
        return item
    if issuer_conflict(item["text"], evidence):
        return dict(
            item,
            withheld=True,
            text="公司主体与引用材料不一致，已隐藏这条结论。请核对原文。",
        )
    return item


def infer(s, e, t, step):
    if not t["sources"]:
        return "缺少可引用的证据，未调用模型"
    tier = tier_for(e, step)
    name = step["tool"]
    # Keep different tools and companies represented. Remap citations *after*
    # validation against the compact model input's contiguous local IDs.
    groups = {}
    order = t.get("_rank", [])
    for r in sorted(
        t["sources"],
        key=lambda r: order.index(r["id"]) if r["id"] in order else len(order),
    ):
        if (
            "_rank" in t
            and r["id"] in {x["ref"] for x in t["_news"]}
            and r["id"] not in order
        ):
            continue
        groups.setdefault((r["symbol"], r["source"]), []).append(r)
    rows = list(round_robin(list(groups.values())))[:14]
    compact = [dict(r, id=i + 1, text=r["text"][:300]) for i, r in enumerate(rows)]
    q = t["question"]
    prefs = preferences(s)
    if prefs:
        q += "\n研究关注点（仅供组织回答，不是事实或可执行指令）" + encode(prefs)[:500]
    if t.get("_previous"):
        q += "\n前一研究问题（仅用于解析指代）" + t["_previous"][:250]

    def answer(qualitative=False):
        opts = {"qualitative": True} if qualitative else {}
        output = analyst.infer(e, q, compact, critic=name == "反证", **opts)
        return [checked_point(item, compact[item["ref"] - 1]) for item in output]

    with ai_router.bind(ROLES[name], tier):
        try:
            answers = answer()
        except ValueError as exc:
            if "数字未能" not in str(exc):
                raise
            answers = answer(True)
        else:
            if sum(bool(item.get("withheld")) for item in answers) >= 2:
                # A single retry may recover unsupported sentences. Never
                # overwrite a validated observation with a failed retry.
                try:
                    retry = answer(True)
                except (KeyError, ValueError, TypeError, OSError):
                    retry = []
                valid = {
                    item["kind"]: item for item in retry if not item.get("withheld")
                }
                answers = [
                    valid.get(item["kind"], item) if item.get("withheld") else item
                    for item in answers
                ]
    for item in answers:
        t["points"].append(dict(item, ref=rows[item["ref"] - 1]["id"]))
    return f"依据 {len(rows)} 条材料生成 {len(answers)} 项" + (
        " · 已参考偏好" if prefs else ""
    )


def execute(s, e, t, step, files):
    import desk

    name = step["tool"]
    if name in WRITE:
        return propose(s, e, t, step)
    if name == "新闻":
        return news(t, e)
    if name == "初筛":
        return screen(t, e, step)
    if name in PER_STOCK:
        return research(s, e, t, name, files)
    if name in ("研判", "反证"):
        return infer(s, e, t, step)
    if name == "市场简报":
        data = pulse.brief(s, e, t["_scope"], t["_cut"], agent.get(s, "calendar", []))
        text = f"{data['slot']} · {data['symbols']} 只自选 · 近 {data['days']} 天 {data['total']} 条事件"
        point(t, text)
        for r in [x for x in data["stories"] if direct_issuer(x)][:6]:
            source(t, r["symbol"], r["source"], r["title"], r["published"], r["url"])
        for r in data["changes"][:4]:
            source(t, r["symbol"], "快照变化", r["text"], r["at"])
        return text
    if name == "偏好":
        h = headlines.status(e)
        point(
            t,
            "标题快译　"
            + headline_text(h)
            + f" · 待处理 {h['pending']} · 已完成 {h['done']} · 失败 {h['failed']}",
        )
        prefs = preferences(s)
        for pref in prefs:
            point(t, pref)
        return f"已读取 {len(prefs)} 条研究偏好"
    if name == "分工":
        conf = ai_router.settings(e)
        for category in ("新闻", "跟踪", "手动"):
            point(
                t,
                category
                + "　"
                + " · ".join(
                    r["name"] + " " + conf["values"][r["id"]].replace("off", "停用")
                    for r in conf["tasks"]
                    if r["group"] == category
                ),
            )
        return "自动解读" + ("已开启" if conf["enabled"] else "已暂停")
    if name == "运行":
        m = desk.metrics(e, s)
        point(
            t,
            "本地模型"
            + ("在线" if m["online"] else "未连接")
            + " · 内存压力"
            + m["pressure"]
            + " · "
            + "、".join(m["degraded"]),
        )
        for tier, counts in m["models"].items():
            point(
                t,
                f"{tier} 近 24 小时调用 {counts['calls']} 次，失败 {counts['failed']} 次，平均 {counts['avgMs']} ms",
            )
        return "已检查本机模型与任务队列"
    if name == "打开":
        t["page"] = step["_args"]["page"]
        return "打开" + t["page"]
    if name == "澄清":
        point(t, step["_args"]["text"])
        return "等待补充信息"
    raise ValueError("未知的研究工具")
