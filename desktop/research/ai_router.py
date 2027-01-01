"""Local-only model admission, durable call accounting and news routing.

Never retain prompts or model replies in the operation log. News, accepted
briefs and first-pass results are the durable queue, not an in-memory mirror.
"""

import contextlib
import contextvars
import fcntl
import json
import os
import re
import sqlite3
import time
from collections import Counter

import wire

LIMIT = {"2B": 120, "9B": 60}
SHARE = {"事件": 35, "财报": 25, "记忆": 15, "宏观产业": 10, "反证": 10, "翻译": 5}
_current = contextvars.ContextVar("ai_task", default=("", False))
HEADLINE = "标题快译"
HEADLINE_LIMIT = 360
SCHEDULE = "财报日程"
NOTICE = "仅公布财报日程，尚无业绩结果"
_EARNINGS = re.compile(
    r"\b(?:earnings|results|financials|quarterly report|q[1-4]|fiscal quarter)\b|"
    r"\b(?:to|will) report on (?:Monday|Tuesday|Wednesday|Thursday|Friday|[A-Za-z]{3,9}\.? \d{1,2}|\d{1,2}[/.-])\b|财报|业绩",
    re.I,
)
_ACTUAL = re.compile(
    r"\b(?:beat[s]?|miss(?:es|ed)?|surpass(?:es|ed)?|topped|posted|reported|"
    r"raises?|cuts?|lowers?|withdraws?|restates?|preliminary results)\b|"
    r"\b(?:eps|revenue|profit|income|earnings)\b.{0,24}(?:[$€£]|\d+(?:\.\d+)?%)|"
    r"超预期|不及预期|上调|下调|营收.{0,12}\d",
    re.I,
)
_CALENDAR = re.compile(
    r"\b(?:re)?schedul(?:e[sd]?|ing)\b|\b(?:sets?|announces?|confirms?|changes?)\b.{0,90}\b(?:date|timing|time|calendar)\b|"
    r"\b(?:to|will|plans to|expects to|is set to)\s+(?:report|release|post|publish|announce|host|hold|discuss|issue)\b|"
    r"\b(?:earnings|results)\b.{0,60}\b(?:release date|call date|to be released|due on|date announced)\b|"
    r"\b(?:announces?|hosts?)\b.{0,100}\b(?:conference call|webcast)\b|"
    r"将于.{0,40}(?:财报|业绩)|(?:财报|业绩).{0,20}(?:日期|时间|日程|电话会议安排)|(?:定于|预定|安排).{0,30}(?:财报|业绩)",
    re.I,
)
CORRECTION = re.compile(
    r"\b(?:correct(?:ed|ion|s)?|restat\w*|amend\w*|retract\w*|clarifi\w*|"
    r"denies|denied|refutes?|reverses?|rescinds?|withdraws?|cancels?)\b|更正|修订|撤回|澄清|否认",
    re.I,
)
_HARD = re.compile(
    r"\b(?:sign(?:s|ed)|wins?|won|awarded|secures?|receives?|terminated?|cancels?|loses?)\b.{0,75}"
    r"\b(?:orders?|contracts?|settlement|deals?|agreements?|approval)\b|"
    r"\b(?:acquires?|acquired|fined|ordered to pay|convicted|dismissed|ruled|"
    r"met .{0,18}endpoint|failed .{0,18}trial|files? for bankruptcy|"
    r"resigns?|defaults? on|restates?|halts? trading|approved|cleared by|"
    r"posts?|reports?|announces?)\b.{0,55}\b(?:eps|results|earnings|revenue|buyback|offering|merger|bankruptcy|dividend)\b|"
    r"\b(?:acquires?|acquired|fined|ordered to pay|convicted|dismissed|ruled|"
    r"met .{0,18}endpoint|failed .{0,18}trial|resigns?|defaults? on|restates?|approved|cleared by)\b",
    re.I,
)
_OUTCOME = re.compile(
    r"\b(?:shipped|delivered|completed|closed|started production|installed|"
    r"authorized|issued|repaid|launched|deployed|opened|settled|dropped|overturned)\b",
    re.I,
)
_UNCERTAIN = re.compile(
    r"\b(?:preview|what to expect|ahead of|estimates?|price targets?|analysts?|"
    r"may|might|could|rumou?rs?|reportedly|in talks|expects?|expected|plans? to|"
    r"non[- ]binding|letter of intent|would|speculation|potential|application for)\b|\?",
    re.I,
)


def is_schedule(title):
    t = " ".join((title or "").split())
    if not _EARNINGS.search(t) or _ACTUAL.search(t):
        return False
    if re.search(
        r"\b(?:reports|posts|releases)\b.{0,65}\b(?:earnings|results)\b|"
        r"\bannounces\b.{0,65}\b(?:earnings|results) (?:and|,|;)\s*(?:hosts?|schedules?|to host|conference)",
        t,
        re.I,
    ):
        return False
    return bool(_CALENDAR.search(t))


def correct_event(ev):
    out = dict(ev or {})
    if not is_schedule(out.get("headline") or out.get("title")):
        return out
    out.update(
        event_type=SCHEDULE,
        stage="预告",
        materiality=0.1,
        direction=None,
        direct_impact=None,
        indirect_impact=None,
        financial_impact=None,
        surprise=None,
        risk_flags=[NOTICE],
    )
    if out.get("perEntity"):
        out["perEntity"] = {
            k: dict(v, direction=None, direct_impact=None, risk_flags=[NOTICE])
            for k, v in out["perEntity"].items()
        }
    return out


def revision(title, stage, body=""):
    """Ignore vendor clocks and URLs. Keep changed numbers, negation and corrections."""
    # Preserve signs, decimals and currency units which wire.norm strips.
    norm = re.sub(r"[^\w+%$€£¥.\-]+", " ", title.casefold()).strip(" .")
    edited = CORRECTION.search(body or "")
    excerpt = body[max(0, edited.start() - 80) : edited.end() + 240] if edited else ""
    return wire.digest(
        json.dumps([norm, stage, wire.norm(excerpt)], ensure_ascii=False)
    )


def event(c, n):
    row = c.execute(
        """SELECT v.payload FROM wire w JOIN wire_event v ON v.wid=w.id
           WHERE w.story=? AND w.rev=? ORDER BY w.id DESC LIMIT 1""",
        (n.get("id"), n.get("updated", n.get("published"))),
    ).fetchone()
    if row:
        result = json.loads(row[0])
        if result.get("headline") == n.get("title"):
            return result
    return {}


def route(engine, n, targets, tag=None):
    import events
    import triage

    tag = tag or {}
    title = n.get("title") or n.get("headline") or ""
    n = dict(n, title=title)
    ev = n.get("_event", n.get("event"))
    if ev is None and engine is not None and n.get("id"):
        with contextlib.closing(engine.db()) as c:
            ev = event(c, n)
    ev = correct_event(ev or {})
    phase = hard_stage = events.stage(title)
    kind = ev.get("event_type") or events.topic(n)
    if phase == "未知":
        phase = ev.get("stage") or "未知"
        if phase == "未知" and tag.get("stage") in triage.STAGES:
            phase = tag["stage"]
    rev = ev.get("effectiveRevision") or revision(
        title, hard_stage, n.get("providerText") or n.get("summary") or ""
    )
    if n.get("sourceChange"):
        rev = wire.digest(rev + n["sourceChange"])
    cluster = (
        ev.get("event_id")
        or n.get("event_id")
        or wire.digest(
            wire.norm(title) + str(sorted(targets)) + (n.get("published") or "")[:10]
        )
    )
    novelty = ev.get("novelty", n.get("novelty"))
    if type(novelty) not in (int, float) or not 0 <= novelty <= 1:
        novelty = None
    conflict = bool(
        ev.get("conflict")
        or any("冲突" in x or "不一致" in x for x in ev.get("risk_flags") or [])
    )
    corrected = bool(
        CORRECTION.search(title)
        or n.get("filing", "").endswith("/A")
        or ev.get("bodyCorrection")
        or n.get("sourceChange")
    )
    if corrected and not ev.get("sameRevision"):
        novelty = max(novelty or 0, 0.65)
        phase = "修正"
    result = dict(
        cluster=cluster,
        revision=rev,
        eventType=kind,
        stage=phase,
        novelty=novelty,
        evidence=False,
    )

    def answer(tier, why, model="rules"):
        return dict(result, priority=tier, reason=why, deep=model == "9B", model=model)

    if is_schedule(title):
        result.update(stage="预告", eventType=SCHEDULE)
        return answer("P4", NOTICE)
    if not targets:
        return answer("P5", "未命中自选")
    if novelty == 0 and not conflict:
        return answer("P5", "同一事件未见有效修订")
    named = triage.named_targets(title, targets)
    issuer = bool(
        named or n.get("filing") or (ev.get("verifiedSpan") and len(targets) == 1)
    )
    priority, why = triage.classify(n, targets, tag.get("kind"))
    actual = re.search(
        r"\b(?:earnings|eps|revenue|results)\b.{0,30}\b(?:beat[s]?|miss(?:es|ed)?|surpass(?:es|ed)?)\b",
        title,
        re.I,
    )
    factual = bool(n.get("filing") and events.filing_topics(n)) or bool(
        not n.get("filing") and (priority == "P0" or _HARD.search(title) or actual)
    )
    span = bool(ev.get("verifiedSpan") and ev.get("evidence"))
    # The model may surface a realized event missed by the urgent keywords.
    # A vote alone cannot establish an issuer, outcome or contradiction.
    candidate = bool(
        tag.get("need") is True
        and tag.get("stage") in ("公告", "执行", "结果", "修正")
        and tag.get("delta") in ("新增", "修订", "冲突")
        and tag.get("kind") in ("财报", "业务", "监管", "资本")
        and tag.get("rationale")
        in ("业绩", "指引", "签约", "监管", "生效", "修订", "矛盾")
        and _OUTCOME.search(title)
        and (kind not in ("其他", "传闻", "评级") or events.amounts(title))
    )
    evidence = issuer and (
        factual
        or span
        or candidate
        or (corrected and kind not in ("其他", "评级", "传闻"))
    )
    result["evidence"] = evidence
    if conflict and issuer and (span or factual):
        return answer("P0", "原文证据冲突，需复核", "9B")
    if (
        (_UNCERTAIN.search(title) and not actual)
        or triage.OPINION.search(title)
        or phase == "传闻"
    ):
        return answer("P3", "观点、预期或传闻，缺少已证实结果", "2B")
    if not issuer and priority in ("P0", "P1"):
        return answer("P2", "尚未核实自选企业与事件的关系", "2B")
    if evidence and corrected:
        return answer("P0", "修订或撤回，需核对新版本", "9B")
    if novelty is None and tag.get("delta") == "重复" and tag.get("compared"):
        return answer("P4", "对照前稿未发现事实增量")
    if novelty is None and tag.get("compared") and tag.get("delta") in triage.DELTAS:
        result["novelty"] = novelty = triage.DELTAS[tag["delta"]]
    if novelty is not None and novelty < 0.5:
        return answer("P3", "已有相近报道，增量较低", "2B")
    if evidence and priority == "P0":
        return answer("P0", "重大事件，核对原文与限定条件", "9B")
    if evidence and candidate:
        return answer(
            "P1", "初筛识别新增事实，标题有主体及进度依据 · " + tag["rationale"], "9B"
        )
    if evidence and (factual or (tag.get("need") and span)):
        if tag.get("need") is False and tag.get("delta") in ("重复", "未知"):
            return answer("P2", "初筛未确认新增结果，保留原文", "2B")
        return answer("P1", "具名主体与新事实，核对经济影响", "9B")
    if priority == "P0":
        priority, why = "P2", "需确认申报事项或原文证据"
    return answer(priority, why, "2B")


# Scheduling stages and model sizes are separate. The model is pinned for a
# complete article (including all its chunks) or a single reasoning pass.
TASKS = (
    ("初筛", "新闻初筛", "识别标题、事件阶段和新增信息", "新闻", "2B"),
    ("翻译复核", "标题复核", "初筛未通过时复查高价值标题的单位与主体", "新闻", "9B"),
    ("事件精读", "重大事件精读", "核对公告与监管事件的全文及影响", "新闻", "9B"),
    ("财报精读", "财报与指引", "提取业绩、指引和限定条件", "新闻", "9B"),
    ("宏观产业精读", "宏观与供应链", "核对行业、政策和上下游传导", "新闻", "9B"),
    ("反证复核", "冲突复核", "优先核对存在矛盾的报道", "新闻", "9B"),
    ("披露研判", "披露跟踪", "依据新的重大披露复查个股假设", "跟踪", "9B"),
    ("记忆研判", "个股记忆", "根据快照变化选择证据与观察项", "跟踪", "9B"),
    ("研究问答", "研究主答", "结合个股或自选组材料回答问题", "手动", "9B"),
    ("独立反证", "独立反证", "单独检查相反证据和证伪条件", "手动", "9B"),
    ("手动精读", "手动精读", "在实时新闻中主动解读原文", "手动", "9B"),
    ("手动研判", "个股研判", "在个股评分中主动研判快照", "手动", "9B"),
    ("财报摘录", "财报摘录", "从 SEC 披露原句中提取要点", "手动", "9B"),
    ("材料问答", "材料分析", "分析在智能研究中提交的新闻或财报节选", "手动", "9B"),
)
DEFAULTS = {k: tier for k, _, _, _, tier in TASKS}
AUTOMATED = {k for k, _, _, group, _ in TASKS if group != "手动"}
_bound = contextvars.ContextVar("ai_binding", default=None)


def validate_choices(values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError("任务列表已变化，请重新载入")
    for k, v in values.items():
        if not isinstance(v, str) or (
            v not in LIMIT and not (v == "off" and k in AUTOMATED)
        ):
            raise ValueError("请选择本机 2B、9B 或停用后台任务")
    return values


def policy_row(c):
    try:
        row = c.execute("SELECT revision,body FROM ai_assignment WHERE id=1").fetchone()
    except sqlite3.OperationalError as exc:
        # Some read-only integrations predate this table.
        if "no such table: ai_assignment" not in str(exc):
            raise
        row = None
    if not row:
        return 0, dict(DEFAULTS)
    return row[0], validate_choices(json.loads(row[1]))


def settings(e):
    with contextlib.closing(e.db()) as c:
        rev, values = policy_row(c)
    return {
        "revision": rev,
        "values": values,
        "enabled": e.automatic(),
        "tasks": [
            {"id": k, "name": name, "detail": detail, "group": group, "default": tier}
            for k, name, detail, group, tier in TASKS
        ],
    }


def save_settings(e, values, revision):
    validate_choices(values)
    with contextlib.closing(e.db()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        actual, _ = policy_row(c)
        if type(revision) is not int or actual != revision:
            raise ValueError("任务分配已被修改，请重新载入后再保存")
        c.execute(
            "INSERT OR REPLACE INTO ai_assignment VALUES(1,?,?)",
            (actual + 1, json.dumps(values, ensure_ascii=False)),
        )
    return settings(e)


def choices(e):
    if not hasattr(e, "db"):
        return dict(DEFAULTS)
    with contextlib.closing(e.db()) as c:
        return policy_row(c)[1]


def tier_for(e, role, override=None):
    tier = choices(e)[role] if override is None else override
    if tier == "off" and override is None:
        raise BlockingIOError("该后台任务已停用")
    if not isinstance(tier, str) or tier not in LIMIT:
        raise ValueError("仅允许选择本机 2B 或 9B 模型")
    return tier


@contextlib.contextmanager
def bind(role, tier):
    if role not in DEFAULTS or tier not in LIMIT:
        raise ValueError("无效的模型任务分配")
    token = _bound.set((role, tier))
    try:
        yield
    finally:
        _bound.reset(token)


def selected():
    return (_bound.get() or (None, "9B"))[1]


def model_name(e, tier=None):
    import triage

    return triage.SMALL if (tier or selected()) == "2B" else e.MODEL


def apply_choices(d, values):
    if d["model"] == "rules":
        return d
    role = article_task(d) if d["deep"] else "初筛"
    tier = values[role]
    if tier == "off" and d["deep"]:
        tier = values["初筛"]
        d.update(deep=False, reason=d["reason"] + " · 已停用该类精读")
    d["model"] = "rules" if tier == "off" else tier
    if tier == "off":
        d["reason"] += " · 初筛已停用"
    return d


def current():
    return _current.get()


def article_task(decision):
    if "冲突" in decision["reason"]:
        return "反证复核"
    if decision["eventType"] in ("财报", "业绩指引"):
        return "财报精读"
    if decision["eventType"] in ("宏观", "供应链", "政策贸易", "竞争格局"):
        return "宏观产业精读"
    return "事件精读"


def setup(c):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS ai_assignment(
          id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_call(
          id INTEGER PRIMARY KEY, at INTEGER, model TEXT, task TEXT, auto INTEGER,
          state TEXT, ms INTEGER, pid INTEGER);
        CREATE INDEX IF NOT EXISTS ai_at ON ai_call(at);
        CREATE TABLE IF NOT EXISTS ai_turn(model TEXT PRIMARY KEY, turn INTEGER);
        CREATE TABLE IF NOT EXISTS ai_retry(
          fingerprint TEXT PRIMARY KEY, attempts INTEGER, due INTEGER, error TEXT);
        CREATE TABLE IF NOT EXISTS ai_done(
          work TEXT PRIMARY KEY, at INTEGER, fingerprint TEXT);
    """)


@contextlib.contextmanager
def task(name, auto=False):
    token = _current.set((name, bool(auto)))
    try:
        yield
    finally:
        _current.reset(token)


@contextlib.contextmanager
def lane(e, name):
    # Separate workers for triage and article I/O. OS releases on abrupt exit.
    with (e.ROOT / ("ai-" + name + ".lock")).open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _category(name):
    for group in SHARE:
        if group in name:
            return group
    if "宏观" in name or "产业" in name:
        return "宏观产业"
    return "事件"


def headline_usage(c, now):
    return c.execute(
        """SELECT count(*) FROM ai_call WHERE at>? AND auto=1
           AND task=? AND state!='cache'""",
        (now - 3600, HEADLINE),
    ).fetchone()[0]


def budget_usage(c, now):
    rows = c.execute(
        """SELECT model,task,count(*) FROM ai_call WHERE at>? AND auto=1
           AND state!='cache' AND task!=? GROUP BY model,task""",
        (now - 3600, HEADLINE),
    ).fetchall()
    out = {}
    for model, limit in LIMIT.items():
        used = sum(n for m, _, n in rows if m == model)
        out[model] = dict(limit=limit, used=used, remaining=max(0, limit - used))
    breakdown = {}
    for name, share in SHARE.items():
        used = sum(n for m, t, n in rows if m == "9B" and _category(t) == name)
        limit = round(LIMIT["9B"] * share / 100)
        breakdown[name] = dict(
            share=share, used=used, limit=limit, borrowed=max(0, used - limit)
        )
    out["9B"]["breakdown"] = breakdown
    return out


def busy(e, now):
    try:
        return now - (e.ROOT / "backtest.busy").stat().st_mtime < 90
    except OSError:
        return False


def allow(e, model, task="研判"):
    """Only automatic calls are subject to these limits. Check under inference_lock."""
    import headlines
    import triage

    now = int(time.time())
    if (
        busy(e, now)
        or (task != HEADLINE and not e.automatic())
        or triage.pressure() >= 2
        or e.battery_delay() < 0
    ):
        return False
    with contextlib.closing(e.db()) as c:
        policy = headlines.config(c)
        if task == HEADLINE:
            return (
                policy["enabled"]
                and policy["tier"] == model
                and headline_usage(c, now) < HEADLINE_LIMIT
            )
        if (
            policy["enabled"]
            and headlines.ready(c, now)
            and headline_usage(c, now) < HEADLINE_LIMIT
        ):
            return False
        quota = budget_usage(c, now)[model]
    return within(quota, model, task)


def within(quota, model, task):
    if not quota["remaining"]:
        return False
    if model == "2B":
        return True
    name = _category(task)
    classes = quota["breakdown"]
    # One spare translation allotment is the upper limit for repairs.
    if name == "翻译" and classes[name]["used"] >= 2 * classes[name]["limit"]:
        return False
    if classes[name]["used"] < classes[name]["limit"]:
        return True
    # Share unused capacity but leave slots for every under-served class.
    reserve = sum(
        (max(0, x["limit"] - x["used"]) + 3) // 4
        for k, x in classes.items()
        if k != name
    )
    return quota["remaining"] > reserve


def hit(e, model, task, auto=False):
    with contextlib.closing(e.db()) as c, c:
        c.execute(
            "INSERT INTO ai_call(at,model,task,auto,state,ms,pid) VALUES(?,?,?,?,'cache',0,?)",
            (int(time.time()), model, task[:32], int(auto), os.getpid()),
        )


@contextlib.contextmanager
def measure(e, model, task=None, auto=None):
    label, background = _current.get()
    task = (task or label or "研判")[:32]
    if auto is None:
        auto = background or getattr(e._worker, "auto", False)
    binding = _bound.get()
    if auto and binding and (binding[1] != model or choices(e)[binding[0]] != model):
        raise BlockingIOError("任务分配已更新，等待重新调度")
    if auto and not allow(e, model, task):
        raise BlockingIOError("自动预算或资源保护")
    with contextlib.closing(e.db()) as c, c:
        key = c.execute(
            "INSERT INTO ai_call(at,model,task,auto,state,pid) VALUES(?,?,?,?,'running',?)",
            (int(time.time()), model, task, int(auto), os.getpid()),
        ).lastrowid
    start = time.monotonic()
    state = "ok"
    try:
        yield
    except BaseException as exc:
        state = (
            "timeout"
            if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower()
            else "failed"
        )
        raise
    finally:
        ms = round((time.monotonic() - start) * 1000)
        with contextlib.suppress(sqlite3.Error), contextlib.closing(e.db()) as c, c:
            c.execute("UPDATE ai_call SET state=?,ms=? WHERE id=?", (state, ms, key))


def work_key(n, targets, decision):
    return wire.digest(
        json.dumps([decision["cluster"], decision["revision"], sorted(targets)])
    )


def plan(c, jobs, quick, now, ready=None):
    """One representative per cluster revision. Never copy text across publishers."""
    import pages

    ready = ready or {}
    if not jobs:
        return {}
    done = {
        k
        for (k,) in c.execute("SELECT work FROM ai_done WHERE at>?", (now - 7 * 86400,))
    }
    saved = {
        k: (full, retry, text_id, bool(body))
        for k, full, retry, text_id, body in c.execute(
            """SELECT b.fingerprint,json_extract(b.body,'$.full'),b.retry,
                    json_extract(b.body,'$.textId'),b.body IS NOT NULL FROM news n
                    JOIN briefs b ON n.id=b.story WHERE n.published >= strftime('%Y-%m-%dT%H:%M:%S','now','-25 hours')"""
        )
    }
    retries = {
        k: (n, due)
        for k, n, due in c.execute("SELECT fingerprint,attempts,due FROM ai_retry")
    }
    values = policy_row(c)[1]
    winners = {}
    result = {}
    for key, n, targets in jobs:
        n["_event"] = event(c, n)
        tag = quick.get(key) or {}
        d = route(None, n, targets, tag)
        full, retry, text_id, body = saved.get(key, (False, 0, None, False))
        opened = ready.get(pages.revision(n)) if ready else None
        if opened and opened != text_id and not full:
            d.update(deep=True, model="9B", reason="用户已打开原文")
        apply_choices(d, values)
        work = work_key(n, targets, d)
        attempts, due = retries.get(key, (0, 0))
        age = max(0, int(now - wire.epoch(n["published"])))
        d.update(
            age=age,
            work=work,
            opened=bool(opened),
            full=bool(full),
            retry=retry,
            failed=attempts,
            due=due,
            saved=body,
            duplicate=False,
        )
        result[key] = d
        if d["priority"] == "P5" and d["novelty"] == 0:
            d["duplicate"] = True
        if opened:
            continue
        if work in done and not full:
            d.update(
                priority="P5",
                reason="同一事件版本已精读",
                model="rules",
                deep=False,
                duplicate=True,
            )
            continue
        rank = (
            bool(full),
            not d["duplicate"],
            bool(n.get("providerText")),
            bool(tag.get("title")),
            age,
        )
        if work in winners:
            other, old = winners[work]
            if rank <= old:
                other = key
            else:
                winners[work] = (key, rank)
            result[other].update(
                priority="P5",
                reason="同一事件版本已排队",
                model="rules",
                deep=False,
                duplicate=True,
            )
        else:
            winners[work] = (key, rank)
    return result


def aging_slot(c, model):
    # Reserve one in four dispatches for an overdue item. Count persisted
    # dispatches so restarting either worker cannot reset its rotation.
    row = c.execute("SELECT turn FROM ai_turn WHERE model=?", (model,)).fetchone()
    return bool(row and row[0] % 4 == 3)


def dispatch(e, model):
    with contextlib.closing(e.db()) as c, c:
        c.execute(
            """INSERT INTO ai_turn VALUES(?,1)
                     ON CONFLICT(model) DO UPDATE SET turn=(ai_turn.turn+1)%4""",
            (model,),
        )


def order(d, aged=True):
    if d["opened"]:
        return (-2, 0)
    if aged and d["age"] >= 1200:
        return (-1, -d["age"])
    if d["priority"] == "P0":
        return (0, 0)
    # Coalesce very recent non-urgent arrivals into one small batch.
    return (1 if d["age"] < 60 else int(d["priority"][1]), 0)


def failure(e, key, error):
    with contextlib.closing(e.db()) as c, c:
        row = c.execute(
            "SELECT attempts FROM ai_retry WHERE fingerprint=?", (key,)
        ).fetchone()
        attempts = (row[0] if row else 0) + 1
        due = int(time.time()) + (90 if attempts == 1 else 1800) if attempts < 3 else 0
        c.execute(
            "INSERT OR REPLACE INTO ai_retry VALUES(?,?,?,?)",
            (key, attempts, due, error[:40]),
        )
    return due


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def status(e):
    import pages
    import triage

    now = int(time.time())
    ready = pages.opened_pages()
    with contextlib.closing(e.db()) as c:
        quick = triage.lookup(c)
        jobs = list(e.recent_news(set(e.watchlist()), c))
        planned = plan(c, jobs, quick, now, ready)
        assigned = policy_row(c)[1]
        budget = budget_usage(c, now)
        calls = []
        for at, model, name, ms, state, auto, pid in c.execute(
            "SELECT at,model,task,ms,state,auto,pid FROM ai_call WHERE at>? ORDER BY id DESC",
            (now - 86400,),
        ):
            if state == "running" and (now - at > 300 or not _alive(pid)):
                state = "interrupted"
            calls.append(
                dict(at=at, model=model, task=name, ms=ms, state=state, auto=bool(auto))
            )
    models = {}
    for model in LIMIT:
        rows = [x for x in calls if x["model"] == model and x["state"] != "cache"]
        counts = Counter(x["state"] for x in rows)
        elapsed = [x["ms"] for x in rows if x["ms"] is not None]
        models[model] = dict(
            calls=len(rows),
            failed=counts["failed"] + counts["timeout"] + counts["interrupted"],
            timeouts=counts["timeout"],
            totalMs=sum(elapsed),
            avgMs=round(sum(elapsed) / max(1, len(elapsed))),
            autoCalls=sum(x["auto"] for x in rows),
            lastAt=rows[0]["at"] if rows else None,
            cacheHits=sum(x["model"] == model and x["state"] == "cache" for x in calls),
        )
    queue = dict(
        quick=0,
        deep=0,
        retry=0,
        running=sum(x["state"] == "running" for x in calls),
        oldestSec=0,
        byPriority={f"P{i}": 0 for i in range(6)},
    )
    for key, d in planned.items():
        if d["full"] or d["model"] == "rules":
            continue
        tag = quick.get(key, {})
        title_retry = (
            tag.get("retry")
            and assigned["初筛"] != "off"
            and not (d["deep"] and d["evidence"] and assigned["翻译复核"] == "off")
        )
        if (d["deep"] and (d["due"] or d["retry"])) or title_retry:
            queue["retry"] += 1
        elif d["failed"] or (d["saved"] and not d["opened"]):
            continue
        elif d["deep"]:
            queue["deep"] += 1
        elif not tag:
            queue["quick"] += 1
        else:
            continue
        queue["byPriority"][d["priority"]] += 1
        queue["oldestSec"] = max(queue["oldestSec"], d["age"])
    degraded = []
    if busy(e, now):
        degraded.append("回测运行中")
    if triage.pressure() >= 2:
        degraded.append("内存压力高")
    if e.battery_delay() < 0:
        degraded.append("低电量")
    quick_tier = assigned["初筛"]
    if (
        quick_tier != "off"
        and e.cached("news:" + quick_tier.lower() + ":backoff")[0] > now - 180
    ):
        degraded.append(quick_tier + " 初筛失败，普通新闻暂用规则")
    for m, quota in budget.items():
        if not quota["remaining"]:
            degraded.append(m + " 自动预算已用完")
    for category, stats in budget["9B"]["breakdown"].items():
        stats["available"] = within(budget["9B"], "9B", category)
        if not stats["available"] and budget["9B"]["remaining"]:
            degraded.append(category + "自动额度暂缓，保留其他任务配额")
    return dict(
        assigned=assigned,
        windowHours=24,
        models=models,
        queue=queue,
        budget=budget,
        degraded=degraded,
        recent=calls[:20],
        fallbacks=sum(
            x["task"] == "翻译复核" and x["auto"] and x["state"] != "cache"
            for x in calls
        ),
        rejected=sum(
            not x.get("title") and x.get("at", 0) >= now - 86400 for x in quick.values()
        ),
        duplicates=sum(d["duplicate"] for d in planned.values()),
        rules=sum(d["model"] == "rules" for d in planned.values()),
        enabled=e.automatic(),
    )
