"""Resumable client-side conversations over the existing desktop IPC boundary."""

import fcntl
import json
import re
import uuid

import agent_tools as tools
import chat_planner
import headlines
from common import encode, now, ticker
from memory_security import sanitize_for_context

ACTIONS = {
    "chatTools",
    "chatHistory",
    "chatClear",
    "chatPlan",
    "chatCompose",
    "chatNext",
    "chatApply",
    "chatCancel",
}


def setup(s):
    s.db.executescript("""
    CREATE TABLE IF NOT EXISTS desk_turn(
        seq INTEGER PRIMARY KEY, identifier TEXT UNIQUE NOT NULL, body TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS desk_preference(
        id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE, at TEXT NOT NULL
    );
    """)


def public(t):
    output = {k: v for k, v in t.items() if not k.startswith("_")}
    output["steps"] = [
        {k: v for k, v in x.items() if not k.startswith("_")} for x in t["steps"]
    ]
    # Enforce current citation checks on conversations restored after upgrades.
    refs = {item["id"]: item for item in t["sources"]}
    output["points"] = [
        tools.checked_point(p, refs[p["ref"]]) if p.get("ref") in refs else p
        for p in t["points"]
    ]
    return output


def history(s, e):
    rows = s.db.execute(
        "SELECT body FROM desk_turn ORDER BY seq DESC LIMIT 16"
    ).fetchall()
    return {
        "turns": [public(json.loads(x[0])) for x in reversed(rows)],
        "preferences": tools.preferences(s),
        "headlines": headlines.status(e),
    }


def latest(s):
    row = s.db.execute(
        "SELECT body FROM desk_turn ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    return json.loads(row[0]) if row else None


def previous(s):
    for row in s.db.execute("SELECT body FROM desk_turn ORDER BY seq DESC LIMIT 16"):
        prior = json.loads(row[0])
        if prior["state"] != "done" or not prior["symbols"]:
            continue
        if not any(
            step["tool"] in ("新闻", "市场简报", *tools.PER_STOCK)
            for step in prior["steps"]
        ):
            continue
        return {
            "question": prior["question"],
            "symbols": prior.get("_focus") or prior["symbols"],
            "days": prior["_days"],
            "today": prior["_today"],
            "tools": [x["tool"] for x in prior["steps"]],
        }
    return {}


def create(s, e, p):
    raw = p.get("question")
    if not isinstance(raw, str) or not 1 <= len(raw.strip()) <= 1000:
        raise ValueError("请输入 1 至 1000 字的研究指令")
    question = sanitize_for_context(raw.strip())
    watch = e.watchlist()
    selected = p.get("symbol") or ""
    model = p.get("tier", "9B")
    if model not in ("2B", "9B"):
        raise ValueError("规划模型仅支持本地 2B 或 9B")
    prev = previous(s)
    context = {
        "symbol": selected if selected in watch else "",
        "watch": watch,
        "previous": prev,
        "preferences": tools.preferences(s),
        "tier": model,
    }
    if p["action"] == "chatCompose":
        # Structured clients use the very same validator, confirmation and
        # executor as chat. There is no generic "run" or prompt-supplied file.
        plan = p.get("plan")
        if not isinstance(plan, dict) or set(plan) - {
            "steps",
            "days",
            "symbols",
            "today",
        }:
            raise ValueError("请检查结构化计划中的字段")
        planner = "接口"
    else:
        plan = chat_planner.plan(e, question, context)
        planner = plan["planner"]
    steps = plan.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 10:
        raise ValueError("每次请安排 1 到 10 个步骤")
    steps = [tools.check_step(step) for step in steps]
    if any(step["tool"] == "澄清" for step in steps) and len(steps) > 1:
        raise ValueError("请先澄清研究范围，再发出操作指令")
    for i, step in enumerate(steps):
        if step["tool"] == "初筛" and not any(x["tool"] == "新闻" for x in steps[:i]):
            raise ValueError("初筛之前需要先读取新闻")
        if step["tool"] == "打开" and i != len(steps) - 1:
            raise ValueError("请把页面跳转安排在最后一步")
    symbols = plan.get("symbols", [])
    if not isinstance(symbols, list) or any(not isinstance(x, str) for x in symbols):
        raise ValueError("请提供自选股代码或自选组")
    if symbols == ["自选"]:
        scope = watch
    else:
        symbols = list(dict.fromkeys(ticker(x) for x in symbols))
        if not set(symbols).issubset(watch):
            raise ValueError("标的已不在自选中，请重新选择")
        scope = symbols
    names = [x["tool"] for x in steps]
    if not scope and any(n in ("新闻", *tools.PER_STOCK, "市场简报") for n in names):
        raise ValueError("请先在行情页添加自选股，并指定要研究的标的")
    if (
        len(scope) > tools.MAX_STOCKS
        and "初筛" not in names
        and any(n in tools.PER_STOCK for n in names)
    ):
        if (
            symbols == ["自选"]
            and "新闻" in names
            and not any(n in tools.WRITE for n in names)
        ):
            # A cheap, explicit limit is safer than quietly researching only the first stocks.
            if len(steps) >= 10:
                raise ValueError("请减少步骤或指定个股后再分析")
            first = next(
                i
                for i, x in enumerate(steps)
                if x["tool"] in (*tools.PER_STOCK, "新闻")
            )
            steps.insert(first, steps.pop(names.index("新闻")))
            steps.insert(first + 1, tools.check_step({"tool": "初筛"}))
            names.insert(first + 1, "初筛")
        else:
            raise ValueError("详细研究请指定至多 4 家公司，或先初筛自选新闻")
    days = plan.get("days", 7)
    today = plan.get("today", False)
    if type(days) is not int or days not in (1, 7, 30, 90) or type(today) is not bool:
        raise ValueError("新闻范围支持今天或最近 1、7、30、90 天")
    at = now()
    detail = []
    if "新闻" in names:
        detail.append("纽约今天发布" if today else f"近 {days} 天发现")
    if symbols == ["自选"]:
        detail.append(f"自选 {len(scope)} 只")
    if "初筛" in names:
        detail.append(
            f"按重要性最多筛 {tools.MAX_SCREEN} 条，下游最多查 {tools.MAX_STOCKS} 家"
        )
    if any(n in tools.WRITE for n in names):
        detail.append("每项改动需确认")
    if not detail:
        detail.append(" → ".join(x.get("tier", "") + x["tool"] for x in steps))
    follow = bool(
        prev
        and re.search("刚才|继续|上次|它|其中|还有|呢|前者|后者|再看|再查", question)
        and set(symbols) & set(prev["symbols"])
    )
    if follow:
        detail.append("沿用上次研究对象")
    t = {
        "id": uuid.uuid4().hex,
        "at": at,
        "question": question,
        "summary": " · ".join(detail),
        "symbols": symbols,
        "planner": planner,
        "state": "running",
        "steps": steps,
        "sources": [],
        "points": [],
        "changes": [],
        "_cut": at,
        "_days": days,
        "_today": today,
        "_scope": scope,
        "_previous": prev.get("question") if follow else "",
    }
    with s.db:
        s.db.execute(
            "INSERT INTO desk_turn(identifier,body) VALUES(?,?)", (t["id"], encode(t))
        )
        s.db.execute(
            "DELETE FROM desk_turn WHERE seq NOT IN (SELECT seq FROM desk_turn ORDER BY seq DESC LIMIT 16)"
        )
    return public(t)


def skip(t):
    for v in t["steps"]:
        if v["state"] == "pending":
            v["state"] = "skipped"
    t.pop("_proposal", None)
    t.pop("confirmation", None)


def finish(t):
    t["state"] = "done"
    if not t["points"] and t["sources"]:
        for r in t["sources"][:6]:
            tools.point(t, r["symbol"] + " · " + r["text"][:190], "fact", r["id"])
    elif not t["points"] and not t.get("page"):
        tools.point(t, "本次没有找到可展示的证据。")
    if len(t["steps"]) > 1:
        t["summary"] = " · ".join([t["summary"], f"已完成 {len(t['steps'])} 步"])


def update(s, e, t, p, files):
    if not t or t["id"] != p.get("id") or t["state"] not in ("running", "confirm"):
        raise ValueError("这项任务已结束或已被替代，请刷新对话")
    action = p["action"]
    if action == "chatCancel":
        t["state"] = "cancelled"
        skip(t)
    else:
        if (action == "chatApply") != (t["state"] == "confirm"):
            raise ValueError("只能确认当前预览中的改动")
        if action == "chatApply" and (
            not t.get("confirmation") or p.get("confirmation") != t["confirmation"]
        ):
            raise ValueError("预览已变化，请重新查看本次改动")
        step = next(x for x in t["steps"] if x["state"] == "pending")
        try:
            if t["_scope"] and not set(t["_scope"]).issubset(e.watchlist()):
                raise ValueError("自选范围已变化，请重新发送任务")
            fn = tools.apply if action == "chatApply" else tools.execute
            step["detail"] = fn(s, e, t, step, files)
            if t["state"] == "confirm":
                t["confirmation"] = uuid.uuid4().hex
            else:
                t.pop("confirmation", None)
                step["state"] = "done"
                if all(v["state"] != "pending" for v in t["steps"]):
                    finish(t)
        except Exception as exc:  # noqa: BLE001 - persist failure at the worker boundary
            # Never include a raw third-party error, local path or prompt.
            message = "该步骤未完成，请检查本地数据及模型服务后重试"
            if (
                type(exc) is ValueError
                and re.search("[一-龥]", str(exc))
                and "://" not in str(exc)
            ):
                message = str(exc)[:160]
            step.update(state="error", detail=message)
            t.update(state="error", error=step["tool"] + " · " + message)
            skip(t)
    with s.db:
        s.db.execute(
            "UPDATE desk_turn SET body=? WHERE identifier=?", (encode(t), t["id"])
        )
    return public(t)


def dispatch(s, e, p, files):
    action = p["action"]
    if action not in ACTIONS:
        raise ValueError("未知对话操作")
    if action == "chatTools":
        return tools.catalog()
    setup(s)
    if action == "chatHistory":
        return history(s, e)
    # Serialize only conversation steps, never the collectors or research DB.
    # A worker crash releases the lock. A read can be resumed on the next call.
    with (s.path / "conversation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("对话步骤正在执行，请稍后再试") from None
        if action == "chatClear":
            with s.db:
                s.db.execute("DELETE FROM desk_turn")
            return history(s, e)
        t = latest(s)
        if action in ("chatPlan", "chatCompose"):
            if t and t["state"] in ("running", "confirm"):
                raise ValueError("请先完成或取消当前任务")
            return create(s, e, p)
        return update(s, e, t, p, files)
