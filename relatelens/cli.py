"""relatelens CLI.

  relatelens schema        GRAPH.rl             show the introspected schema and grounding hints
  relatelens check         GRAPH.rl "MATCH ..." run the pre-execution checks on a query (no LLM)
  relatelens check         GRAPH.rl -f DIR      lint every query in .cypher/.cql files (CI gate: exit 1 on issues)
  relatelens explain-empty GRAPH.rl "MATCH ..." diagnose why a query returns 0 rows (no LLM)
  relatelens ask           GRAPH.rl "question"  answer a question (needs an OpenAI-compatible LLM endpoint)
  relatelens mcp           GRAPH.rl             serve the tools over MCP (stdio); needs `pip install relatelens[mcp]`
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .context import GraphContext
from .llm import OpenAICompatLLM
from .pipeline import RelateLens


def _table(columns: list[str], rows: list[list], limit: int) -> str:
    shown = rows[:limit]
    cells = [[str(c) for c in columns]] + [[json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
                                             for v in r] for r in shown]
    widths = [min(40, max(len(r[i]) for r in cells)) for i in range(len(columns))]
    fmt = lambda r: "  ".join(c[:40].ljust(w) for c, w in zip(r, widths))  # noqa: E731
    out = [fmt(cells[0]), "  ".join("-" * w for w in widths)] + [fmt(r) for r in cells[1:]]
    if len(rows) > limit:
        out.append(f"... {len(rows) - limit} more rows")
    return "\n".join(out)


CYPHER_SUFFIXES = (".cypher", ".cql")


def split_statements(text: str) -> list[tuple[int, str]]:
    """(1-based start line, statement) for each `;`-separated statement, ignoring `;` inside strings and comments."""
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    i, line, start, n = 0, 1, None, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" and c != "`" else 1
            chunk = text[i:j + 1]
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            i = j
            continue
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n - 2 if j < 0 else j
            line += text.count("\n", i, j + 2)
            i = j + 2
            continue
        elif c == ";":
            stmt = "".join(buf).strip()
            if stmt:
                out.append((start or line, stmt))
            buf, start = [], None
            i += 1
            continue
        else:
            chunk = c
        if start is None and not chunk.isspace():
            start = line
        buf.append(chunk)
        line += chunk.count("\n")
        i += len(chunk)
    stmt = "".join(buf).strip()
    if stmt:
        out.append((start or line, stmt))
    return out


def _cypher_files(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in CYPHER_SUFFIXES)
        elif p.exists():
            files.append(p)
        else:
            raise FileNotFoundError(p)
    return files


def _check(args) -> int:
    targets: list[tuple[str, int | None, str]] = []  # (source, line, cypher)
    if args.cypher:
        targets.append(("<argument>", None, args.cypher))
    try:
        for f in _cypher_files(args.file or []):
            targets += [(str(f), ln, q) for ln, q in split_statements(f.read_text())]
    except FileNotFoundError as e:
        print(f"relatelens check: no such file or directory: {e}", file=sys.stderr)
        return 2
    if not targets:
        print("relatelens check: give a query or --file", file=sys.stderr)
        return 2
    ctx = GraphContext.from_db(args.db, examples=False)
    results = []
    with RelateLens(args.db, llm=None, context=ctx) as lens:
        for src, ln, q in targets:
            results.append({"source": src, "line": ln, "cypher": q, "issues": lens.check(q)})
    flagged = [r for r in results if r["issues"]]
    if args.json:
        print(json.dumps({"checked": len(results), "with_issues": len(flagged), "results": results},
                         indent=2, ensure_ascii=False))
    elif len(results) == 1 and results[0]["source"] == "<argument>":
        print("\n".join(f"- {i}" for i in results[0]["issues"]) or "No issues found.")
    else:
        for r in flagged:
            where = f"{r['source']}:{r['line']}"
            first = re.sub(r"\s+", " ", r["cypher"])[:100]
            print(f"{where}: {first}")
            print("\n".join(f"  - {i}" for i in r["issues"]))
        print(f"{len(results)} quer{'y' if len(results) == 1 else 'ies'} checked, {len(flagged)} with issues.")
    return 1 if flagged else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="relatelens", description="Grounded, self-repairing Text2Cypher for Relate.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("schema", help="show the introspected schema and grounding hints")
    s.add_argument("db")

    c = sub.add_parser("check", help="run the pre-execution checks on Cypher queries (no LLM); exit 1 on issues")
    c.add_argument("db")
    c.add_argument("cypher", nargs="?", help="a query; or use --file")
    c.add_argument("-f", "--file", action="append", metavar="PATH",
                   help="a .cypher/.cql file or a directory of them (repeatable); statements split on ';'")
    c.add_argument("--json", action="store_true", help="print results as JSON")

    e = sub.add_parser("explain-empty", help="diagnose why a Cypher query returns 0 rows")
    e.add_argument("db")
    e.add_argument("cypher")

    a = sub.add_parser("ask", help="answer a question in plain English")
    a.add_argument("db")
    a.add_argument("question")
    a.add_argument("--base-url", help="OpenAI-compatible endpoint (default: $RELATELENS_BASE_URL)")
    a.add_argument("--model", help="model name (default: $RELATELENS_MODEL)")
    a.add_argument("--thinking", action="store_true", help="let reasoning models think (slower)")
    a.add_argument("--no-hints", action="store_true", help="omit example edges and duplicate-name notes")
    a.add_argument("--json", action="store_true", help="print the full answer as JSON")
    a.add_argument("--rows", type=int, default=20, help="rows to print")
    a.add_argument("--evidence", action="store_true", help="show the subgraph connecting question and answer")
    a.add_argument("--mermaid", help="also write the evidence subgraph as a Mermaid diagram to this file")

    m = sub.add_parser("mcp", help="serve schema/check/run/ask as MCP tools over stdio")
    m.add_argument("db")
    m.add_argument("--base-url", help="OpenAI-compatible endpoint for `ask` (default: $RELATELENS_BASE_URL)")
    m.add_argument("--model", help="model name (default: $RELATELENS_MODEL)")

    args = ap.parse_args(argv)

    if args.cmd == "mcp":
        from .mcp_server import serve

        serve(args.db, OpenAICompatLLM(base_url=args.base_url, model=args.model))
        return 0

    if args.cmd == "schema":
        ctx = GraphContext.from_db(args.db)
        print(ctx.schema_text())
        hints = ctx.hints_text()
        if hints:
            print("\n" + hints)
        return 0

    if args.cmd == "check":
        return _check(args)

    if args.cmd == "explain-empty":
        ctx = GraphContext.from_db(args.db, examples=False)
        with RelateLens(args.db, llm=None, context=ctx) as lens:
            issues = lens.check(args.cypher)
            if issues:
                print("\n".join(f"- {i}" for i in issues))
                return 1
            notes = lens.explain_empty(args.cypher)
        if not notes:
            print("Query pattern and filters match rows (not empty).")
            return 0
        print("\n".join(f"- {n}" for n in notes))
        return 0

    llm = OpenAICompatLLM(base_url=args.base_url, model=args.model, thinking=args.thinking)
    with RelateLens(args.db, llm, hints=not args.no_hints) as lens:
        ans = lens.ask(args.question)
        ev = lens.evidence(ans) if (args.evidence or args.mermaid) and ans.status == "ok" else None
    if args.json:
        print(json.dumps(ans.to_dict(), indent=2, ensure_ascii=False, default=str))
        return 0 if ans.status != "error" else 1
    if ans.entities:
        print("Linked: " + ", ".join(f"{n} (:{lab})" for n, lab in ans.entities))
    for i, att in enumerate(ans.attempts, 1):
        if att.issues:
            print(f"\nAttempt {i} had issues (repaired):" if i < len(ans.attempts) else f"\nAttempt {i} issues:")
            print("\n".join(f"  - {x}" for x in att.issues))
    print(f"\nCypher:\n{ans.cypher}\n")
    if ans.status == "error":
        print(f"Error: {ans.error}", file=sys.stderr)
        return 1
    if ans.status == "empty":
        print("(no rows)")
    elif ans.row_details:
        cols = ans.columns + ["about"]
        rows = [r + ["; ".join(str(v) for v in d.values())] for r, d in zip(ans.rows, ans.row_details)]
        print(_table(cols, rows, args.rows))
    else:
        print(_table(ans.columns, ans.rows, args.rows))
    for n in ans.notes:
        print(f"Note: {n}")
    if ev is not None:
        print("\nEvidence:" if ev.edges else "\nEvidence: no connecting subgraph found")
        print("\n".join(f"  {t}" for t in ev.triples()))
        if ev.missing_seeds:
            print(f"  (not connected: {', '.join(ev.missing_seeds)})")
        if args.mermaid:
            Path(args.mermaid).write_text(ev.to_mermaid())
            print(f"  Mermaid diagram written to {args.mermaid}")
    print(f"\n{len(ans.rows)} rows · {ans.llm_calls} LLM call(s) · {ans.llm_seconds}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
