"""Run Cypher against a Relate database in a child process that can be killed.

Relate has no query timeout, and Python connections are bound to the thread that opened them, so each
Runner owns one child process with one read-only connection. A query that runs too long kills and
restarts the child instead of hanging the caller.
"""
from __future__ import annotations

import math
import multiprocessing as mp
from typing import Any

ROW_CAP = 20000


def to_plain(v: Any) -> Any:
    """Convert Relate values into JSON-friendly Python values."""
    if v is None or isinstance(v, (bool, str, int)):
        return v
    if isinstance(v, float):
        if math.isnan(v):
            return "NaN"
        r = round(v, 4)
        return int(r) if r.is_integer() else r
    if isinstance(v, (list, tuple)):
        return [to_plain(x) for x in v]
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()
        except Exception:  # noqa: BLE001
            pass
    return str(v)


def _child(pipe, path: str) -> None:
    import relate

    db = None
    while True:
        try:
            msg = pipe.recv()
        except (EOFError, OSError):
            return
        if msg is None:
            return
        mode, q, params = msg
        try:
            if db is None:
                db = relate.connect(path, read_only=True)
            if mode == "explain":
                s = db.execute("EXPLAIN " + q, params or {}).consume()
                pipe.send({"ok": True, "notifications": [
                    {"gql_status": n.get("gql_status"), "title": n.get("title"), "description": n.get("description")}
                    for n in (s.notifications or [])]})
            else:
                cur = db.execute(q, params or {})
                cols = list(cur.columns or [])
                fetched = cur.fetchmany(ROW_CAP + 1)
                rows = [[to_plain(rec[c]) for c in cols] if cols else [to_plain(x) for x in rec.values()] for rec in fetched]
                pipe.send({"ok": True, "columns": cols, "rows": rows[:ROW_CAP], "truncated": len(rows) > ROW_CAP})
        except Exception as exc:  # noqa: BLE001
            pipe.send({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                       "gql_status": getattr(exc, "gql_status", None)})


class Runner:
    def __init__(self, path: str, run_timeout: float = 20.0, explain_timeout: float = 10.0) -> None:
        self.path = path
        self.run_timeout = run_timeout
        self.explain_timeout = explain_timeout
        self._ctx = mp.get_context("spawn")
        self._start()

    def _start(self) -> None:
        self._pipe, child = self._ctx.Pipe()
        self._proc = self._ctx.Process(target=_child, args=(child, self.path), daemon=True)
        self._proc.start()

    def _call(self, mode: str, q: str, params: dict | None, timeout: float) -> dict[str, Any]:
        self._pipe.send((mode, q, params))
        if self._pipe.poll(timeout):
            return self._pipe.recv()
        self._proc.kill()
        self._proc.join()
        self._start()
        return {"ok": False, "error": f"Timeout: query ran longer than {timeout:g}s", "timeout": True}

    def explain(self, q: str, params: dict | None = None) -> dict[str, Any]:
        return self._call("explain", q, params, self.explain_timeout)

    def run(self, q: str, params: dict | None = None) -> dict[str, Any]:
        return self._call("run", q, params, self.run_timeout)

    def close(self) -> None:
        try:
            self._pipe.send(None)
            self._proc.join(2)
        except Exception:  # noqa: BLE001
            pass
        if self._proc.is_alive():
            self._proc.kill()

    def __enter__(self) -> "Runner":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
