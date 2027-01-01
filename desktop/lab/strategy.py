"""Static project inspection, in-memory helper imports and strategy API."""

import ast
import importlib.abc
import importlib.util
import math
import sys
from types import MappingProxyType


def inspect(files):
    params, issues, imports = {}, [], set()
    native = None
    if "main.py" not in files:
        return dict(
            params={},
            issues=[dict(file="main.py", line=1, message="缺少入口 main.py")],
            imports=[],
        )
    for name, source in files.items():
        if not name.endswith(".py"):
            continue
        line = 1
        try:
            tree = ast.parse(source, name)
            compile(tree, name, "exec")
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(n.name for n in node.names)
                if isinstance(node, ast.ImportFrom):
                    imports.add(node.module or ".")
            if name != "main.py":
                continue
            classes = [
                n
                for n in tree.body
                if isinstance(n, ast.ClassDef)
                and any(
                    getattr(base, "id", getattr(base, "attr", "")) == "QCAlgorithm"
                    for base in n.bases
                )
            ]
            if len(classes) > 1:
                raise ValueError("main.py 只允许一个 QCAlgorithm 入口")
            if classes:
                native = classes[0].name
                if not any(
                    isinstance(m, ast.FunctionDef) and m.name == "initialize"
                    for m in classes[0].body
                ):
                    raise ValueError(
                        "原生 Python 策略需定义 initialize(self)，请使用小写方法名"
                    )
                for node in ast.walk(classes[0]):
                    if isinstance(node, ast.Call) and getattr(
                        node.func, "attr", ""
                    ) in ("add_universe", "AddUniverse"):
                        line = node.lineno
                        raise ValueError(
                            "本地没有 QC 宇宙数据，请改用日线股票池或已适配的 on_close 策略"
                        )
                    if (
                        isinstance(node, ast.Call)
                        and getattr(node.func, "attr", "")
                        in ("GetParameter", "get_parameter")
                        and node.args
                    ):
                        key = getattr(node.args[0], "value", None)
                        if (
                            isinstance(key, str)
                            and key.isidentifier()
                            and key not in ("__proto__", "constructor")
                        ):
                            value = (
                                getattr(node.args[1], "value", "")
                                if len(node.args) > 1
                                else ""
                            )
                            params[key] = (
                                value if type(value) in (float, int, bool, str) else ""
                            )
            if not native and not any(
                isinstance(n, ast.FunctionDef) and n.name == "on_close"
                for n in tree.body
            ):
                raise ValueError("入口需定义 QCAlgorithm 子类或 def on_close(ctx)")
            for n in tree.body:
                if isinstance(n, ast.Assign) and any(
                    isinstance(a, ast.Name) and a.id == "PARAMS" for a in n.targets
                ):
                    line = n.lineno
                    d = ast.literal_eval(n.value)
                    if not isinstance(d, dict) or not all(
                        isinstance(k, str)
                        and k.isidentifier()
                        and k not in ("__proto__", "constructor")
                        and type(v) in (float, int, bool, str)
                        and (type(v) is not float or math.isfinite(v))
                        for k, v in d.items()
                    ):
                        raise ValueError(
                            "PARAMS 只支持字符串键与数值、布尔或字符串字面量"
                        )
                    params = d
        except Exception as exc:
            issues.append(
                dict(
                    file=name, line=getattr(exc, "lineno", line) or 1, message=str(exc)
                )
            )
    return dict(params=params, issues=issues, imports=sorted(imports), native=native)


class Modules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, files):
        self.files = files

    def find_spec(self, fullname, path, target=None):
        base = fullname.replace(".", "/")
        for suffix in (".py", "/__init__.py"):
            if base + suffix in self.files:
                return importlib.util.spec_from_loader(
                    fullname, self, origin=base + suffix, is_package=suffix != ".py"
                )

    def exec_module(self, module):
        name = module.__spec__.origin
        exec(compile(self.files[name], name, "exec"), module.__dict__)


def load(files, overrides):
    check = inspect(files)
    if check["issues"]:
        raise ValueError(check["issues"][0])
    defaults = check["params"]
    if set(overrides) - set(defaults):
        raise ValueError("参数与当前策略快照不一致")
    for k, v in overrides.items():
        if not (
            type(v) is type(defaults[k])
            or type(defaults[k]) in (float, int)
            and type(v) in (int, float)
        ):
            raise ValueError(f"{k} 参数类型不匹配")
    sys.meta_path.append(Modules(files))
    import types

    module = types.ModuleType("strategy_main")
    sys.modules[module.__name__] = module
    scope = module.__dict__
    scope["__file__"] = "main.py"
    exec(compile(files["main.py"], "main.py", "exec"), scope)
    return scope[check["native"] or "on_close"], {**defaults, **overrides}


class Context:
    def __init__(self, engine, bars, params, due, actions=(), events=()):
        self.config = MappingProxyType(
            {k: v for k, v in engine.cfg.items() if type(v) in (int, float, bool, str)}
        )
        self.actions = tuple(tuple(action) for action in actions)
        self.fills = tuple(
            MappingProxyType(
                {k: o[k] for k in ("symbol", "qty", "fill", "phase", "fee")}
            )
            for o in events
            if o["status"] == "成交"
        )
        self.date = engine.date
        self.bars = MappingProxyType(bars)
        # Only the current session is materialised. No store, cursor, or future keys.
        self.signals = MappingProxyType(
            {
                symbol: MappingProxyType(row)
                for symbol, row in getattr(engine, "today_signals", {}).items()
            }
        )
        self.positions = MappingProxyType(
            {s: p["qty"] for s, p in engine.positions.items()}
        )
        self.cash = engine.cash
        self.receivable = engine.receivable
        self.equity = engine.nav()
        self.params = MappingProxyType(params)
        self.state = engine.state
        self.rebalance = due
        self._history = engine.history
        self.requests, self.candidates, self.notes = [], [], []

    def bars_5m(self, symbol):
        """Today's completed regular US session, exchange clock, raw prices."""
        if not hasattr(self, "_minutes"):
            raise ValueError("请先在回测配置中启用 5 分钟研究数据")
        if symbol not in self._minutes:
            raise ValueError("5 分钟数据只支持指定池内代码")
        return self._minutes[symbol]

    def history(self, symbol, n):
        if not isinstance(n, int) or not 1 <= n <= 512:
            raise ValueError("历史窗口需为 1–512")
        return list(self._history.get(symbol, ()))[-n:]

    def log(self, message):
        self.notes.append(str(message)[:600])

    def candidate(self, symbol, **factors):
        self.candidates.append(dict(symbol=symbol, factors=factors))

    def order(
        self, symbol, qty, kind="market", price=None, reason="策略委托", **factors
    ):
        self.requests.append(
            dict(
                symbol=symbol,
                qty=qty,
                kind=kind,
                price=price,
                reason=reason,
                factors=factors,
            )
        )

    def target(self, symbol, weight, reason="目标权重", **factors):
        self.requests.append(
            dict(
                symbol=symbol,
                weight=weight,
                kind="market",
                reason=reason,
                factors=factors,
            )
        )

    def close(self, symbol, reason="策略清仓", **factors):
        self.target(symbol, 0, reason, **factors)

    def channel_entry(
        self,
        symbol,
        weight,
        version="1.9",
        skip_mid=True,
        take_mid=False,
        reason="通道买入",
        **factors,
    ):
        """Submit at T close. Use the selected model's original line throughout."""
        if not self.config.get("signals") or not self.config.get("dayProtection"):
            raise ValueError("通道委托需要启用信号字典和买入首日保护")
        if version not in ("1.8", "1.9"):
            raise ValueError("通道委托的轨道版本需为 1.8 或 1.9")
        if type(skip_mid) is not bool or type(take_mid) is not bool:
            raise ValueError("通道的开盘跳过和触中退出开关必须为布尔值")
        self.requests.append(
            dict(
                symbol=symbol,
                kind="channel",
                weight=weight,
                version=version,
                skip_mid=skip_mid,
                take_mid=take_mid,
                reason=reason,
                factors=factors,
            )
        )

    def cancel(self, symbol):
        self.requests.append(dict(symbol=symbol, kind="cancel"))

    def liquidate(self, reason="全部清仓"):
        for symbol in self.positions:
            self.close(symbol, reason)
