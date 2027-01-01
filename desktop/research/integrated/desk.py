"""Trusted IPC for the local research desk. No user supplied file paths or model endpoints."""

import datetime as dt
import json
import time
from collections import Counter

import agent
import ai_router
import analyst
import catalyst_lab
import evidence_desk
import pulse
from common import NY, digest, encode, now, ticker
from memory_security import sanitize_for_context

LABELS = {
    **catalyst_lab.FEATURES,
    "expectation_gap": "单季营收预期差",
    "guidance_change": "同季指引中点变化",
    "macro_exposure": "10 年美债收益率敏感度",
    "evidence_strength": "已核实原句占比",
    "contradiction_score": "有据方向冲突度",
    "event_stage": "最新事件阶段编码",
    "novelty_score": "最近事件增量",
    "catalyst_exhaustion": "利好回吐强度",
    "supply_chain_impact": "已核实的供应链路径数",
}
STAGES = {
    "未知": 0,
    "传闻": 1,
    "初步": 2,
    "公告": 3,
    "执行": 4,
    "结果": 5,
    "修正": 6,
    "日程通知": 7,
}


def setup(s):
    agent.setup(s)
    pulse.setup(s)
    analyst.setup(s)
    s.db.execute("""CREATE TABLE IF NOT EXISTS desk_template(
        id INTEGER PRIMARY KEY, question TEXT NOT NULL, main TEXT NOT NULL,
        critic TEXT NOT NULL, whole INTEGER NOT NULL,
        UNIQUE(question,main,critic,whole))""")


def templates(s, e, p):
    action = p["action"]
    if action == "saveTemplate":
        q = p.get("question")
        if not isinstance(q, str) or not 1 <= len(q.strip()) <= 400:
            raise ValueError("任务内容限 1 至 400 字")
        q = sanitize_for_context(q.strip())
        if not q:
            raise ValueError("请填写研究任务")
        main = ai_router.tier_for(e, "研究问答", p.get("mainTier"))
        other = (
            ai_router.tier_for(e, "独立反证", p.get("criticTier"))
            if p.get("critic", True) is not False
            else "off"
        )
        with s.db:
            s.db.execute(
                "INSERT OR IGNORE INTO desk_template(question,main,critic,whole) VALUES(?,?,?,?)",
                (q, main, other, int(p.get("watch") is True)),
            )
    elif action == "deleteTemplate":
        if type(p.get("id")) is not int:
            raise ValueError("请选择常用任务")
        with s.db:
            s.db.execute("DELETE FROM desk_template WHERE id=?", (p["id"],))
    return [
        {"id": i, "question": q, "main": m, "critic": c, "whole": bool(w)}
        for i, q, m, c, w in s.db.execute(
            "SELECT id,question,main,critic,whole FROM desk_template ORDER BY id DESC"
        )
    ]


def metrics(e, s):
    out = ai_router.status(e)
    out["review"] = analyst.audits(s)
    out["state"] = agent.get(s, "deskStatus")
    out["agentEnabled"] = agent.active(s) and agent.get(s, "aiOn", True)
    out["pressure"] = {1: "正常", 2: "较高", 4: "紧张"}.get(e.triage.pressure(), "未知")
    out["loaded"] = []
    out["online"] = False
    import requests

    try:
        with requests.Session() as http:
            http.trust_env = False
            r = http.get(
                "http://127.0.0.1:11434/api/ps",
                allow_redirects=False,
                timeout=(0.5, 1.5),
            )
            r.raise_for_status()
            models = r.json().get("models") or []
            out["loaded"] = [
                {"name": x["name"], "gb": round(x["size"] / 2**30, 1)}
                for x in models
                if x["name"] in (e.MODEL, e.triage.SMALL)
            ]
            out["online"] = True
    except (requests.RequestException, ValueError, KeyError, TypeError):
        out["degraded"].append("Ollama 未连接")
    return out


def extended(s, e, sym, at, files, dossier=None):
    base = dossier or evidence_desk.build(s, e, sym, at)
    report = catalyst_lab.build(s, e, sym, at, files)
    features = dict(report["features"])
    features.update({k: v for k, v in base.get("features", {}).items() if k in LABELS})
    rows = pulse.chains(e, [sym], at, 7)
    verified = [r for r in rows if r["confirmed"] and r["type"] != "财报日程"]
    votes = Counter(r["direction"] for r in verified if r["direction"] in (-1, 1))
    directional = sum(votes.values())
    features.update(
        evidence_strength=round(len(verified) / len(rows), 4) if rows else None,
        contradiction_score=round(2 * min(votes[1], votes[-1]) / directional, 4)
        if directional
        else None,
        event_stage=STAGES.get(rows[0]["stage"]) if rows else None,
        novelty_score=rows[0].get("novelty") if rows else None,
        catalyst_exhaustion=features.get("giveback"),
        supply_chain_impact=base.get("features", {}).get("supply_chain_impact"),
    )
    return {
        "features": features,
        "sections": report["sections"],
        "day": report["day"],
        "labels": LABELS,
        "stages": STAGES,
        "at": at,
        "symbol": sym,
    }


def freeze(s, sym, study, answer=None):
    model = None
    if answer:
        model = {
            "available": answer["at"],
            "model": answer["model"]
            + " / "
            + answer["version"]
            + " #"
            + str(answer["id"]),
        }
    return catalyst_lab.archive(s, sym, study["at"], study["features"], model=model)


def projection(s, sym, at):
    base = catalyst_lab.history(s, sym, at, 40)
    return {"rows": base, "labels": LABELS, "stages": STAGES, "at": at, "symbol": sym}


def export(s, sym, days, at):
    """The first completed NY session strictly after receipt gets the last snapshot."""
    from bisect import bisect_right

    sym = ticker(sym)
    rows = catalyst_lab.history(s, sym, at, 2500)
    today = min(
        dt.datetime.fromisoformat(at).astimezone(NY).date(), dt.datetime.now(NY).date()
    )
    sessions = sorted({dt.date.fromisoformat(d) for d in days})
    sessions = [d for d in sessions if d < today and d.weekday() < 5]
    cuts = {}
    for row in rows:
        day = dt.datetime.fromisoformat(row["available"]).astimezone(NY).date()
        idx = bisect_right(sessions, day)
        if idx >= len(sessions) or (sessions[idx] - day).days > 5:
            continue
        target = sessions[idx].isoformat()
        if target in cuts:
            continue
        numbers = {k: v for k, v in row["features"].items() if v is not None}
        if numbers:
            cuts[target] = {"available": row["available"], "features": numbers}
        if len(cuts) == 252:
            break
    if not cuts:
        raise ValueError(
            "尚无归档后已结束的下一交易日。保留快照，等待市场日历和日线更新。"
        )
    return {
        "cuts": dict(sorted(cuts.items())),
        "symbol": sym,
        "start": min(cuts),
        "end": max(cuts),
    }


def pending(s, e, watch, at):
    """Pick an eligible changed release, scanning past completed or deferred work."""
    tier = ai_router.choices(e)["披露研判"]
    if tier == "off":
        return None
    events = pulse.chains(e, watch, at, 1)
    allowed = {}
    for row in sorted(events, key=lambda v: -v["weight"]):
        if (
            row["weight"] < 0.75
            or not row["confirmed"]
            or row["type"] == "财报日程"
            or row.get("novelty") == 0
        ):
            continue
        state = "deskDeep:" + row["symbol"] + ":" + digest(row["key"])
        token = digest(
            encode(
                [
                    row.get(k)
                    for k in (
                        "title",
                        "type",
                        "stage",
                        "evidence",
                        "direction",
                        "novelty",
                    )
                ]
            )
        )
        if agent.get(s, state) == token:
            continue
        retry = agent.get(s, state + ":retry", {})
        if retry.get("token") == token and retry.get("due", 0) > time.time():
            continue
        task = (
            "财报研究"
            if row["type"] in ("财报", "业绩指引")
            else "宏观产业"
            if row["type"] in ("宏观", "供应链", "政策贸易", "竞争格局")
            else "事件复核"
        )
        if task not in allowed:
            allowed[task] = ai_router.allow(e, tier, task)
        if allowed[task]:
            return row, state, token, task
    return None


def schedule(s, e, files, paused):
    """At most one rotating dossier and one receiving-time feature cut per pass."""
    watch = e.watchlist()
    if not watch or not agent.active(s):
        return
    pulse.setup(s)
    analyst.setup(s)
    at = now()
    calendar = agent.get(s, "calendar", [])
    pulse.brief(s, e, watch, at, calendar, persist=True)
    if ai_router.busy(e, time.time()):
        return
    job = None
    if not paused and agent.get(s, "aiOn", True) and e.automatic():
        job = pending(s, e, watch, at)
    if job:
        focus, state, token, task = job
        sym = focus["symbol"]
    else:
        last = agent.get(s, "deskCursor", 0)
        sym = watch[last % len(watch)]
        with s.db:
            agent.put(s, "deskCursor", last + 1)
    prior = agent.get(s, "deskSync:" + sym, "")
    if (
        not job
        and prior
        and (
            dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(prior)
        ).total_seconds()
        < 1800
    ):
        return
    result = evidence_desk.sync(s, e, sym, at, files)
    at = now()
    dossier = evidence_desk.build(s, e, sym, at)
    study = extended(s, e, sym, at, files, dossier)
    previous = catalyst_lab.features_at(s, sym, at)
    if (
        not previous
        or previous["features"] != study["features"]
        or previous["at"][:10] != at[:10]
    ):
        freeze(s, sym, study)
    with s.db:
        agent.put(s, "deskSync:" + sym, at)
        agent.put(
            s,
            "deskStatus",
            dict(
                at=at,
                symbol=sym,
                text="档案与特征已检查",
                **{k: v for k, v in result.items() if k != "symbol"},
            ),
        )
    if not job:
        return False
    question = "分析首条披露如何改变已有研究假设，区分尚待核实的影响。"
    try:
        ans = analyst.answer(
            s,
            e,
            sym,
            at,
            question,
            dossier["sections"] + study["sections"],
            critique=False,
            auto=True,
            focus=focus,
            task=task,
        )
        freeze(s, sym, study, ans)
        with s.db:
            agent.put(s, state, token)
            agent.put(s, state + ":retry", {})
            agent.put(s, "worker", sym + " · 新披露已复核")
    except BlockingIOError:
        return True
    except Exception as exc:  # noqa: BLE001 - a failed model or snapshot must end this cycle
        with s.db:
            agent.put(s, state + ":retry", {"token": token, "due": time.time() + 900})
            agent.put(
                s,
                "deskStatus",
                {
                    "at": now(),
                    "symbol": sym,
                    "text": "研判延后 15 分钟 · " + type(exc).__name__,
                },
            )
    return True


def dispatch(s, e, p, files):
    setup(s)
    action = p.get("action", "overview")
    watch = e.watchlist()
    at = now()
    if action != "history" and (p.get("at") or p.get("asOf")):
        raise ValueError("仅历史特征查询允许指定时点")
    if isinstance(action, str) and action.startswith("chat"):
        import agent_chat

        return agent_chat.dispatch(s, e, p, files)
    if action in ("templates", "saveTemplate", "deleteTemplate"):
        return templates(s, e, p)
    if action in ("assignments", "assign"):
        if action == "assign":
            data = ai_router.save_settings(e, p.get("values"), p.get("revision"))
        else:
            data = ai_router.settings(e)
        data["agentEnabled"] = agent.active(s) and agent.get(s, "aiOn", True)
        return data
    if action == "status":
        return metrics(e, s)
    if action == "automatic":
        if type(p.get("value")) is not bool:
            raise ValueError("请检查自动推理选项")
        e.set_auto({"enabled": p["value"]})
        return metrics(e, s)
    if action == "brief":
        key = digest(encode(sorted(watch)))
        saved = s.db.execute(
            "SELECT slot,at FROM desk_brief WHERE scope=? ORDER BY at DESC LIMIT 25",
            (key,),
        ).fetchall()
        if p.get("slot"):
            row = s.db.execute(
                "SELECT body FROM desk_brief WHERE scope=? AND slot=?", (key, p["slot"])
            ).fetchone()
            if not row:
                raise ValueError("所选自选组无此简报")
            data = json.loads(row[0])
        else:
            data = pulse.brief(s, e, watch, at, agent.get(s, "calendar", []))
        return dict(data, archive=[{"slot": r[0], "at": r[1]} for r in saved])
    sym = ticker(p.get("symbol") or "")
    if sym not in watch:
        raise ValueError("请先选择自选股")
    scope = "WATCH" if p.get("watch") is True else sym
    if action == "answers":
        return {"items": analyst.history(s, scope), "review": analyst.audits(s)}
    if action == "review":
        analyst.review(s, scope, p.get("id"), p.get("label"))
        return {"items": analyst.history(s, scope), "review": analyst.audits(s)}
    if action == "history":
        when = p.get("asOf") or dt.datetime.now(dt.UTC).isoformat()
        return projection(s, sym, when)
    if action == "export":
        return export(
            s,
            sym,
            agent.review.calendar(files)
            if files.get("calendar")
            else agent.get(s, "calendar", []),
            at,
        )
    if action == "study":
        return sanitize_for_context(extended(s, e, sym, at, files))
    if action == "sync":
        result = evidence_desk.sync(s, e, sym, at, files)
        study = extended(s, e, sym, now(), files)
        row = freeze(s, sym, study)
        return dict(result, available=row["available"])
    if action == "ask":
        if not isinstance(p.get("question", ""), str):
            raise ValueError("请填写研究问题")
        whole = scope == "WATCH"
        sections = []
        if not whole:
            base = evidence_desk.build(s, e, sym, at)
            study = extended(s, e, sym, at, files, base)
            sections = base["sections"] + study["sections"]
        ans = analyst.answer(
            s,
            e,
            sym,
            at,
            p.get("question", ""),
            sections,
            watch=watch if whole else None,
            critique=p.get("critic", True) is not False,
            main_tier=p.get("mainTier"),
            critic_tier=p.get("criticTier"),
        )
        if not whole and not ans.get("cached"):
            freeze(s, sym, study, ans)
        return ans
    if action != "overview":
        raise ValueError("未知研究台任务")
    info = evidence_desk.build(s, e, sym, at)
    events = pulse.chains(e, [sym], at, 30)
    questions = info.get("questions") or []
    if events and events[0]["type"] == "财报日程":
        questions = ["目前只有日程，还是已经有正式业绩与可比指引？", *questions]
    snap = agent.stock(s, sym) or {}
    return sanitize_for_context(
        {
            "symbol": sym,
            "at": at,
            "sections": info["sections"],
            "events": events[:45],
            "questions": questions,
            "flags": snap.get("flags", []),
            "change": snap.get("change"),
            "score": (snap.get("ratings") or {}).get("overall"),
            "memo": agent.note(s, sym),
            "calendar": [r for r in events if r["day"] and r["day"] >= at[:10]][:6],
            "status": agent.get(s, "deskStatus"),
            "answers": analyst.history(s, sym, 3),
        }
    )
