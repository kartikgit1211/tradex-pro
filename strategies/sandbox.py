"""AST validator and isolated subprocess sandbox controller (Rule 9)."""

from __future__ import annotations

import ast
import contextlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from strategies.sdk import (
    FillEvent,
    OrderBookSnapshot,
    StrategyContext,
    StrategyOrderIntent,
    TickEvent,
    TimerEvent,
)

PROHIBITED_MODULES = frozenset(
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
        "builtins",
        "pty",
        "fcntl",
        "signal",
        "resource",
    }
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
        "strategies",
        "strategies.sdk",
    }
)

PROHIBITED_CALLS = frozenset(
    {"eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars"}
)
PROHIBITED_ATTRS = frozenset(
    {
        "__subclasses__",
        "__globals__",
        "__builtins__",
        "__code__",
        "__closure__",
        "__mro__",
        "__bases__",
        "__class__",
        "__dict__",
    }
)


class SandboxSecurityError(Exception):
    """Raised when user strategy code violates AST or runtime sandbox constraints."""


class SandboxExecutionError(Exception):
    """Raised when sandboxed strategy execution times out, exceeds memory, or crashes."""


@dataclass(frozen=True, slots=True)
class SandboxLimits:
    """Resource limits enforced on user strategy subprocesses."""

    memory_limit_mb: int = 256
    callback_timeout_ms: int = 500
    init_timeout_ms: int = 2000
    max_total_runtime_sec: float = 30.0
    max_log_bytes: int = 262_144


def validate_strategy_ast(source_code: str) -> None:
    """Statically parse and reject prohibited imports, builtins, and dunder escapes."""
    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        raise SandboxSecurityError(f"Strategy syntax error: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if alias.name in PROHIBITED_MODULES or top in PROHIBITED_MODULES:
                    raise SandboxSecurityError(f"Prohibited import: {alias.name}")
                if alias.name not in ALLOWED_IMPORTS and top not in ALLOWED_IMPORTS:
                    raise SandboxSecurityError(f"Import not in sandbox whitelist: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            top = mod.split(".", 1)[0]
            if mod in PROHIBITED_MODULES or top in PROHIBITED_MODULES:
                raise SandboxSecurityError(f"Prohibited import from: {mod}")
            if mod not in ALLOWED_IMPORTS and top not in ALLOWED_IMPORTS:
                raise SandboxSecurityError(f"Import not in sandbox whitelist: {mod}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in PROHIBITED_CALLS:
                raise SandboxSecurityError(f"Prohibited builtin call: {node.func.id}")
        elif isinstance(node, ast.Attribute) and node.attr in PROHIBITED_ATTRS:
            raise SandboxSecurityError(f"Prohibited attribute access: {node.attr}")


class SandboxedStrategyRunner:
    """Runs user-supplied strategy code inside an isolated, resource-limited subprocess."""

    def __init__(
        self,
        *,
        source_code: str,
        class_name: str | None = None,
        params: dict[str, Any] | None = None,
        limits: SandboxLimits | None = None,
    ) -> None:
        validate_strategy_ast(source_code)
        self.source_code = source_code
        self.class_name = class_name
        self.params = dict(params or {})
        self.limits = limits or SandboxLimits()
        self._proc: subprocess.Popen[str] | None = None
        self._tmpdir: tempfile.TemporaryDirectory[str] | None = None
        self._stdout_q: queue.Queue[str] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._start_time = 0.0

    def __enter__(self) -> SandboxedStrategyRunner:
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()

    def start(self) -> None:
        """Spawn isolated Python subprocess and initialize user Strategy."""
        repo_root = str(Path(__file__).resolve().parent.parent)
        runner_path = str(Path(__file__).resolve().parent / "sandbox_runner.py")
        self._tmpdir = tempfile.TemporaryDirectory(prefix="tradex_sandbox_")

        clean_env: dict[str, str] = {
            "PYTHONPATH": repo_root,
            "TRADEX_SANDBOX_MEM_MB": str(self.limits.memory_limit_mb),
            "PYTHONNOUSERSITE": "1",
        }
        if os.name == "nt" and "SYSTEMROOT" in os.environ:
            clean_env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]

        creation_flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        self._proc = subprocess.Popen(
            [sys.executable, "-I", "-B", runner_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=self._tmpdir.name,
            env=clean_env,
            creationflags=creation_flags,
        )
        self._start_time = time.monotonic()
        self._reader_thread = threading.Thread(target=self._pump_stdout, daemon=True)
        self._reader_thread.start()

        resp = self._rpc(
            {
                "op": "INIT",
                "code": self.source_code,
                "class_name": self.class_name,
                "params": self.params,
            },
            timeout_sec=self.limits.init_timeout_ms / 1000.0,
        )
        if not resp.get("ok"):
            self.stop()
            raise SandboxExecutionError(resp.get("error", "Failed to initialize strategy"))

    def _pump_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        for line in self._proc.stdout:
            self._stdout_q.put(line)

    def _check_resources(self) -> None:
        if self._proc is None:
            raise SandboxExecutionError("Sandbox subprocess is not running")
        if time.monotonic() - self._start_time > self.limits.max_total_runtime_sec:
            self.stop()
            raise SandboxExecutionError("Strategy exceeded max_total_runtime_sec")
        try:
            p = psutil.Process(self._proc.pid)
            rss_bytes = p.memory_info().rss
            for child in p.children(recursive=True):
                with contextlib.suppress(psutil.NoSuchProcess):
                    rss_bytes += child.memory_info().rss
            rss_mb = rss_bytes / (1024 * 1024)
            if rss_mb > self.limits.memory_limit_mb:
                self.stop()
                raise SandboxExecutionError(
                    f"Strategy exceeded memory limit ({rss_mb:.1f} MB > "
                    f"{self.limits.memory_limit_mb} MB)"
                )
        except psutil.NoSuchProcess:
            pass

    def _rpc(self, payload: dict[str, Any], *, timeout_sec: float) -> dict[str, Any]:
        self._check_resources()
        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            self.stop()
            raise SandboxExecutionError(f"Sandbox pipe write failed: {exc}") from exc

        deadline = time.monotonic() + timeout_sec
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                self.stop()
                raise SandboxExecutionError(f"Strategy callback timed out after {timeout_sec:.3f}s")
            try:
                line = self._stdout_q.get(timeout=min(0.05, rem))
                self._check_resources()
                return dict(json.loads(line))
            except queue.Empty:
                self._check_resources()
                if self._proc.poll() is not None:
                    err_out = ""
                    if self._proc.stderr is not None:
                        err_out = self._proc.stderr.read(500)
                    self.stop()
                    raise SandboxExecutionError(
                        f"Sandbox process exited unexpectedly ({err_out.strip()})"
                    ) from None

    def _invoke(self, op: str, ctx: StrategyContext, payload: dict[str, Any]) -> None:
        resp = self._rpc(
            {
                "op": op,
                "cash": ctx.cash,
                "positions": ctx.positions,
                "payload": payload,
            },
            timeout_sec=self.limits.callback_timeout_ms / 1000.0,
        )
        if not resp.get("ok"):
            raise SandboxExecutionError(resp.get("error", "Strategy callback failed"))
        for o in resp.get("orders", []):
            ctx.pending_orders.append(
                StrategyOrderIntent(
                    symbol=str(o["symbol"]),
                    side=str(o["side"]),
                    order_type=str(o["order_type"]),
                    qty=str(o["qty"]),
                    limit_price=str(o["limit_price"]) if o.get("limit_price") is not None else None,
                    tif=str(o.get("tif", "GTC")),
                )
            )
        for cid in resp.get("cancels", []):
            ctx.pending_cancellations.append(str(cid))
        for log_line in resp.get("logs", []):
            ctx.log(str(log_line))

    def on_tick(self, ctx: StrategyContext, tick: TickEvent) -> None:
        self._invoke(
            "ON_TICK",
            ctx,
            {
                "symbol": tick.symbol,
                "timestamp_iso": tick.timestamp_iso,
                "open": tick.open,
                "high": tick.high,
                "low": tick.low,
                "close": tick.close,
                "volume": tick.volume,
                "bid": tick.bid,
                "ask": tick.ask,
                "data_source": tick.data_source,
            },
        )

    def on_order_book(self, ctx: StrategyContext, book: OrderBookSnapshot) -> None:
        self._invoke(
            "ON_BOOK",
            ctx,
            {
                "symbol": book.symbol,
                "timestamp_iso": book.timestamp_iso,
                "bids": [list(pair) for pair in book.bids],
                "asks": [list(pair) for pair in book.asks],
            },
        )

    def on_fill(self, ctx: StrategyContext, fill: FillEvent) -> None:
        self._invoke(
            "ON_FILL",
            ctx,
            {
                "order_id": fill.order_id,
                "symbol": fill.symbol,
                "side": fill.side,
                "qty": fill.qty,
                "price": fill.price,
                "fee": fill.fee,
                "timestamp_iso": fill.timestamp_iso,
            },
        )

    def on_timer(self, ctx: StrategyContext, timer: TimerEvent) -> None:
        self._invoke(
            "ON_TIMER",
            ctx,
            {"timestamp_iso": timer.timestamp_iso, "step_index": timer.step_index},
        )

    def stop(self) -> None:
        """Terminate subprocess tree cleanly and delete temporary directory."""
        if self._proc is not None:
            try:
                parent = psutil.Process(self._proc.pid)
                for child in parent.children(recursive=True):
                    child.kill()
            except psutil.NoSuchProcess:
                pass
            if self._proc.poll() is None:
                self._proc.kill()
                self._proc.wait(timeout=2)
            self._proc = None
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None
