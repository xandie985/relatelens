"""MCP server: RelateLens tools for coding agents and other MCP clients.

    relatelens mcp graph.rl                # stdio transport
    {"mcpServers": {"relatelens": {"command": "relatelens", "args": ["mcp", "/path/to/graph.rl"]}}}

Tools (all read-only):
  schema()              schema plus grounding hints (example edges, duplicate names)
  check(cypher)         pre-execution issues for a query, without running it
  run(cypher)           check, then execute if clean (or always, with force=true)
  explain_empty(cypher) diagnose why a query returns 0 rows via two-phase COUNT {} bisection
  ask(question)         plain-English question -> checked, repaired Cypher and its rows (needs an LLM endpoint)
"""
from __future__ import annotations

import threading
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import checks
from .llm import LLM, OpenAICompatLLM
from .pipeline import RelateLens

MAX_ROWS = 200
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _rows(rows: list[list[Any]]) -> dict[str, Any]:
    return {"rows": rows[:MAX_ROWS], "row_count": len(rows), "truncated": len(rows) > MAX_ROWS}


def build_server(db_path: str, llm: LLM | None = None, **lens_kwargs: Any) -> MCPServer:
    lock = threading.Lock()
    state: dict[str, RelateLens] = {}

    def lens() -> RelateLens:
        if "lens" not in state:
            state["lens"] = RelateLens(db_path, llm or OpenAICompatLLM(), **lens_kwargs)
        return state["lens"]

    server = MCPServer(
        "relatelens",
        instructions=("Query a Relate graph database. Call `schema` first. Use `check` or `run` for Cypher you write "
                      "yourself (problems come back with fixes, e.g. the exact entity name to use), `explain_empty` "
                      "when a query returns 0 rows, or `ask` to turn a plain-English question into checked Cypher."),
    )

    @server.tool(annotations=READ_ONLY)
    def schema() -> str:
        """The graph schema (labels, properties, relationship directions) plus grounding hints: real example edges
        and which labels have non-unique names."""
        with lock:
            ctx = lens().ctx
            return ctx.schema_text() + ("\n\n" + ctx.hints_text() if ctx.hints_text() else "")

    @server.tool(annotations=READ_ONLY)
    def check(cypher: str) -> dict[str, Any]:
        """Check a Cypher query against the live graph without running it: unknown labels/types/properties,
        reversed directions, entity names that don't exist (with the closest real ones), disconnected MATCH clauses
        and EXPLAIN warnings."""
        with lock:
            issues = lens().check(cypher)
        return {"ok": not issues, "issues": issues}

    @server.tool(annotations=READ_ONLY)
    def run(cypher: str, force: bool = False) -> dict[str, Any]:
        """Check a read-only Cypher query and execute it if no issues are found (or regardless, with force=true).
        Also reports result-level problems (merged duplicate names, likely reversed same-label relationships)."""
        with lock:
            lz = lens()
            issues = lz.check(cypher)
            if issues and not force:
                return {"ok": False, "issues": issues, "executed": False}
            res = lz.runner.run(cypher)
            if not res["ok"]:
                return {"ok": False, "issues": issues, "executed": True, "error": res["error"]}
            issues += checks.name_grouping_issues(cypher, res["rows"], lz.ctx)
            issues += checks.direction_issues(cypher, res["rows"], lz.ctx, lz.runner.run)
            empty_notes = lz.explain_empty(cypher) if not res["rows"] else []
            return {"ok": not issues, "issues": issues, "executed": True, "columns": res["columns"],
                    **_rows(res["rows"]), "empty_notes": empty_notes}

    @server.tool(annotations=READ_ONLY)
    def explain_empty(cypher: str) -> dict[str, Any]:
        """Diagnose why a valid Cypher query returns 0 rows using two-phase COUNT {} bisection (topology hops first,
        then individual WHERE predicates and a likely_empty check)."""
        with lock:
            lz = lens()
            issues = lz.check(cypher)
            if issues:
                return {"ok": False, "issues": issues, "notes": []}
            notes = lz.explain_empty(cypher)
        return {"ok": True, "issues": [], "notes": notes}

    @server.tool(annotations=READ_ONLY)
    def ask(question: str, evidence: bool = False) -> dict[str, Any]:
        """Answer a plain-English question: RelateLens links entities, writes Cypher, checks it against the graph,
        repairs it if needed and runs it. Returns the final Cypher, the rows and every attempt with its issues.
        With evidence=true, also returns the subgraph connecting the question's entities to the answer."""
        with lock:
            a = lens().ask(question)
            ev = lens().evidence(a).to_dict() if evidence and a.status == "ok" else None
        return {"evidence": ev, "status": a.status, "cypher": a.cypher, "columns": a.columns, **_rows(a.rows),
                "row_details": (a.row_details or [])[:MAX_ROWS], "notes": a.notes, "error": a.error,
                "linked_entities": a.entities, "attempts": [vars(x) for x in a.attempts],
                "unresolved_issues": a.unresolved_issues, "llm_calls": a.llm_calls}

    return server


def serve(db_path: str, llm: LLM | None = None, **lens_kwargs: Any) -> None:
    build_server(db_path, llm, **lens_kwargs).run()
