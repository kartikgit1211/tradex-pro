"""Isolated subprocess worker executing user-supplied Strategy code (Rule 9)."""

from __future__ import annotations

import builtins
import json
import os
import sys
from typing import Any

# Python `-I` (isolated mode) strips both cwd and PYTHONPATH from sys.path.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from strategies.sdk import (  # noqa: E402
    FillEvent,
    OrderBookSnapshot,
    Strategy,
    StrategyContext,
    TickEvent,
    TimerEvent,
)

ALLOWED_IMPORTS = frozenset(
    {
        "math",
        "statistics",
        "decimal",
        "collections",
        "dataclasses",
        "typing",
        "itertools",
        "functools",
        "strategies.sdk",
        "strategies",
    }
)

BLOCKED_MODULES = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "socket",
        "ssl",
        "http",
        "urllib",
        "requests",
        "httpx",
        "pathlib",
        "shutil",
        "ctypes",
        "importlib",
        "multiprocessing",
        "threading",
        "asyncio",
        "pickle",
        "marshal",
        "tempfile",
        "glob",
        "io",
    }
)


def _install_import_and_memory_guard(memory_limit_mb: int) -> None:
    """Install strict runtime import hook and POSIX RLIMIT_AS when supported."""
    if os.name == "posix":
        try:
            import resource

            limit_bytes = memory_limit_mb * 1024 * 1024
            rlimit_as = getattr(resource, "RLIMIT_AS", None)
            setrlimit = getattr(resource, "setrlimit", None)
            if rlimit_as is not None and setrlimit is not None:
                setrlimit(rlimit_as, (limit_bytes, limit_bytes))
        except Exception:
            pass

    real_import = builtins.__import__

    def restricted_import(
        name: str,
        globals_: dict[str, Any] | None = None,
        locals_: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        top = name.split(".", 1)[0]
        if name in BLOCKED_MODULES or top in BLOCKED_MODULES:
            raise ImportError(f"Sandbox blocked prohibited module import: {name}")
        if name not in ALLOWED_IMPORTS and top not in ALLOWED_IMPORTS:
            raise ImportError(f"Sandbox blocked non-whitelisted import: {name}")
        return real_import(name, globals_, locals_, fromlist, level)

    builtins.__import__ = restricted_import  # type: ignore[assignment]


def _build_safe_globals() -> dict[str, Any]:
    safe_builtins = {
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "enumerate": enumerate,
        "filter": filter,
        "float": float,
        "int": int,
        "isinstance": isinstance,
        "len": len,
        "list": list,
        "map": map,
        "max": max,
        "min": min,
        "pow": pow,
        "range": range,
        "reversed": reversed,
        "round": round,
        "set": set,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "zip": zip,
        "Exception": Exception,
        "ValueError": ValueError,
        "TypeError": TypeError,
        "KeyError": KeyError,
        "IndexError": IndexError,
        "RuntimeError": RuntimeError,
        "super": super,
        "issubclass": issubclass,
        "__import__": builtins.__import__,
        "__build_class__": builtins.__build_class__,
        "__name__": "__sandbox_strategy__",
        "object": object,
    }
    return {
        "__builtins__": safe_builtins,
        "Strategy": Strategy,
        "StrategyContext": StrategyContext,
        "TickEvent": TickEvent,
        "OrderBookSnapshot": OrderBookSnapshot,
        "FillEvent": FillEvent,
        "TimerEvent": TimerEvent,
    }


def _load_strategy_instance(code: str, class_name: str | None, params: dict[str, Any]) -> Strategy:
    ns = _build_safe_globals()
    exec(compile(code, "<user_strategy>", "exec"), ns, ns)
    target_cls: type[Strategy] | None = None
    if class_name and class_name in ns and isinstance(ns[class_name], type):
        cand = ns[class_name]
        if issubclass(cand, Strategy):
            target_cls = cand
    if target_cls is None:
        for obj in ns.values():
            if isinstance(obj, type) and issubclass(obj, Strategy) and obj is not Strategy:
                target_cls = obj
                break
    if target_cls is None:
        raise ValueError("No Strategy subclass found in user code")
    return target_cls(params=params)


def main() -> None:
    mem_mb = int(os.environ.get("TRADEX_SANDBOX_MEM_MB", "256"))
    _install_import_and_memory_guard(mem_mb)

    strategy: Strategy | None = None
    ctx = StrategyContext()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req["op"]
            if op == "STOP":
                sys.stdout.write(json.dumps({"ok": True}) + "\n")
                sys.stdout.flush()
                break

            if op == "INIT":
                strategy = _load_strategy_instance(
                    req["code"], req.get("class_name"), req.get("params") or {}
                )
                sys.stdout.write(json.dumps({"ok": True}) + "\n")
                sys.stdout.flush()
                continue

            if strategy is None:
                raise RuntimeError("Strategy not initialized")

            ctx.cash = str(req.get("cash", "0"))
            ctx.positions = {str(k): str(v) for k, v in (req.get("positions") or {}).items()}
            payload = req["payload"]

            if op == "ON_TICK":
                strategy.on_tick(ctx, TickEvent(**payload))
            elif op == "ON_BOOK":
                book = OrderBookSnapshot(
                    symbol=payload["symbol"],
                    timestamp_iso=payload["timestamp_iso"],
                    bids=tuple((str(p), str(q)) for p, q in payload["bids"]),
                    asks=tuple((str(p), str(q)) for p, q in payload["asks"]),
                )
                strategy.on_order_book(ctx, book)
            elif op == "ON_FILL":
                strategy.on_fill(ctx, FillEvent(**payload))
            elif op == "ON_TIMER":
                strategy.on_timer(ctx, TimerEvent(**payload))
            else:
                raise ValueError(f"Unknown sandbox op: {op}")

            orders, cancels, logs = ctx.pop_actions()
            resp = {
                "ok": True,
                "orders": [
                    {
                        "symbol": o.symbol,
                        "side": o.side,
                        "order_type": o.order_type,
                        "qty": o.qty,
                        "limit_price": o.limit_price,
                        "tif": o.tif,
                    }
                    for o in orders
                ],
                "cancels": cancels,
                "logs": logs,
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        except Exception as exc:
            sys.stdout.write(
                json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}) + "\n"
            )
            sys.stdout.flush()


if __name__ == "__main__":
    main()
