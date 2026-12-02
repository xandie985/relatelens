"""link -> ground -> generate -> check -> repair -> run."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import checks, disambiguate
from .context import GraphContext
from .linking import Links, link
from .llm import LLM, Completion, OpenAICompatLLM, extract_cypher
from .runner import Runner

PROMPT = """You translate questions into Cypher for a property-graph database (Neo4j-compatible Cypher).

Graph schema:
{schema}
{grounding}
Question: {question}

Write one read-only Cypher query that answers the question. Return only the query, no explanation. Return only the properties or values asked for (e.g. n.name rather than the bare node n, and no extra columns)."""

REPAIR = """{base}

Your previous query:
{query}

Checking it against the database found these problems:
{issues}

Write a corrected query. Return only the query, no explanation."""


@dataclass
class Attempt:
    cypher: str
    issues: list[str]


@dataclass
class Answer:
    question: str
    cypher: str
    status: str                      # "ok" | "empty" | "error"
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    error: str | None = None
    entities: list[tuple[str, str]] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    unresolved_issues: list[str] = field(default_factory=list)
    # for rows whose names are shared by several nodes: per row, {column index: description of that node}
    row_details: list[dict[int, str]] | None = None
    notes: list[str] = field(default_factory=list)
    llm_calls: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    llm_seconds: float = 0.0

    @property
    def repaired(self) -> bool:
        return len(self.attempts) > 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RelateLens:
    """Ask questions of a Relate database in plain English.

    >>> lens = RelateLens("graph.rl", OpenAICompatLLM(base_url="http://localhost:8080/v1", model="qwen"))
    >>> lens.ask("Which players played for the Chicago Bulls?").rows
    """

    def __init__(self, db_path: str | Path, llm: LLM | None = None, *, context: GraphContext | None = None,
                 hints: bool = True, linking: bool = True, checks: bool = True, postcheck: bool = True,
                 max_repairs: int = 2, run_timeout: float = 20.0) -> None:
        """Stages can be switched off for ablations: `hints` (example edges + duplicate-name notes), `linking`
        (entity / categorical-value linking), `checks` (static + EXPLAIN checks before running), `postcheck`
        (result-aware name-grouping check). `max_repairs=0` disables the repair loop entirely."""
        self.db_path = str(db_path)
        self.llm = llm or OpenAICompatLLM()
        self.ctx = context or GraphContext.from_db(self.db_path)
        self.hints = hints
        self.linking = linking
        self.checks = checks
        self.postcheck = postcheck
        self.max_repairs = max_repairs
        self.runner = Runner(self.db_path, run_timeout=run_timeout)

    def close(self) -> None:
        self.runner.close()

    def __enter__(self) -> "RelateLens":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    def prompt(self, question: str, links: Links | None = None) -> str:
        if links is None:
            links = link(question, self.ctx) if self.linking else Links([], [])
        grounding = "\n".join(x for x in (self.ctx.hints_text() if self.hints else "", links.prompt_text()) if x)
        return PROMPT.format(schema=self.ctx.schema_text(), grounding=f"\n{grounding}\n" if grounding else "",
                             question=question)

    def check(self, cypher: str) -> list[str]:
        """All pre-execution issues for a query (static checks + EXPLAIN). Empty list = looks fine."""
        issues = checks.static_issues(cypher, self.ctx) + checks.explain_issues(self.runner.explain(cypher), cypher)
        return list(dict.fromkeys(issues))

    def explain_empty(self, cypher: str) -> list[str]:
        """Diagnose why a valid query returns 0 rows via two-phase COUNT {} bisection."""
        return checks.explain_empty(cypher, self.ctx, self.runner.run)

    def ask(self, question: str) -> Answer:
        links = link(question, self.ctx) if self.linking else Links([], [])
        base = self.prompt(question, links)
        usage: dict[str, int] = {}
        calls = 0
        seconds = 0.0

        def generate(prompt: str) -> str:
            nonlocal calls, seconds
            c: Completion = self.llm.complete(prompt)
            calls += 1
            seconds += c.seconds
            for k, v in c.usage.items():
                usage[k] = usage.get(k, 0) + v
            return extract_cypher(c.text)

        cypher = generate(base)
        attempts: list[Attempt] = []
        result: dict[str, Any] | None = None
        for rnd in range(self.max_repairs + 1):
            issues = self.check(cypher) if self.checks else []
            result = None
            if not issues:
                result = self.runner.run(cypher)
                if not result["ok"]:
                    issues = [f"Execution failed: {result['error']}"]
                elif self.postcheck:
                    issues = (checks.name_grouping_issues(cypher, result["rows"], self.ctx)
                              + checks.direction_issues(cypher, result["rows"], self.ctx, self.runner.run))
            attempts.append(Attempt(cypher, issues))
            if not issues or rnd == self.max_repairs:
                break
            cypher = generate(REPAIR.format(base=base, query=cypher, issues="\n".join(f"- {i}" for i in issues)))
        if result is None:
            result = self.runner.run(cypher)

        dedupe_notes: list[str] = []
        if self.postcheck and result["ok"] and not attempts[-1].issues:
            q2 = checks.dedupe_rewrite(cypher, result["rows"], self.ctx)
            r2 = self.runner.run(q2) if q2 else None
            if r2 and r2["ok"] and checks.is_pure_dedupe(result["rows"], r2["rows"]):
                dedupe_notes = [f"Removed {len(result['rows']) - len(r2['rows'])} repeated row(s): the same nodes were "
                                f"reached by several paths, so the query now de-duplicates by node."]
                cypher, result = q2, r2

        unresolved = attempts[-1].issues if attempts[-1].cypher == cypher else []
        if result["ok"] and result["rows"]:
            row_details, notes = self._disambiguate(cypher, result)
            notes = dedupe_notes + notes
        elif result["ok"] and not result["rows"]:
            row_details, notes = None, self.explain_empty(cypher)
        else:
            row_details, notes = None, []
        if result["ok"]:
            status = "ok" if result["rows"] else "empty"
        else:
            status = "error"
        return Answer(question=question, cypher=cypher, status=status, columns=result.get("columns", []),
                      rows=result.get("rows", []), error=result.get("error"), entities=links.entities,
                      attempts=attempts, unresolved_issues=unresolved, llm_calls=calls, usage=usage,
                      llm_seconds=round(seconds, 2), row_details=row_details, notes=notes)

    def evidence(self, answer: Answer, **kwargs: Any):
        """The subgraph connecting the question's entities to the answer (PPR -> prize-collecting Steiner tree).
        Needs the `evidence` extra (numpy, pcst_fast)."""
        from .evidence import explain

        return explain(self.runner.run, self.ctx, answer.entities, answer.rows, cypher=answer.cypher, **kwargs)

    def _disambiguate(self, cypher: str, result: dict[str, Any]) -> tuple[list[dict[int, str]] | None, list[str]]:
        shared = disambiguate.shared_names_in(result["rows"], self.ctx)
        if not shared:
            return None, []
        var_label, _ = checks.bindings(cypher, self.ctx)
        aug = disambiguate.augment(cypher, self.ctx, var_label)
        if aug:
            q2, added = aug
            r2 = self.runner.run(q2)
            if r2["ok"] and len(r2["rows"]) == len(result["rows"]):
                # drop the added columns and make sure the original answer is reproduced exactly
                about_pos = [i + k + 1 for k, (i, _lab) in enumerate(added)]
                base_rows = [[c for j, c in enumerate(r) if j not in about_pos] for r in r2["rows"]]
                if base_rows == result["rows"]:
                    details = [{i: r[p] for (i, lab), p in zip(added, about_pos)
                                if r[p] is not None and r[i] in shared.get(lab, ())} for r in r2["rows"]]
                    return details, []
        notes = [f"{name!r} refers to {self.ctx.names_by_label[lab].count(name)} different :{lab} nodes."
                 for lab, names in shared.items() for name in names[:5]]
        return None, notes
