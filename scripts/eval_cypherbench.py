#!/usr/bin/env python3
"""Evaluate RelateLens on CypherBench with per-stage ablations.

The benchmark data is not shipped with this repo. Point the script at a CypherBench `test.json` and a directory
of Relate graphs named `<domain>.rl` (one per CypherBench domain). Runs are resumable: records are appended to
`<out>/<tag>.jsonl` and finished (question, arm) pairs are skipped on restart.

Arms (comma-separated with --arms):
  baseline    full schema, zero-shot, no linking, no checks, no repair
  full        everything on
  no_hints    full minus example edges / duplicate-name notes
  no_link     full minus entity / categorical-value linking
  no_checks   full minus pre-execution checks (static + EXPLAIN); repair only on execution errors
  no_post     full minus the result-aware name-grouping check

Example:
  python scripts/eval_cypherbench.py --questions path/to/test.json --graphs path/to/graphs \\
      --base-url http://localhost:8080/v1 --model qwen --arms baseline,full --tag all844
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from relatelens import GraphContext, OpenAICompatLLM, RelateLens  # noqa: E402
from relatelens.scoring import mcnemar_exact, rows_match, rows_match_lenient  # noqa: E402

ARMS = {
    "baseline": dict(hints=False, linking=False, checks=False, postcheck=False, max_repairs=0),
    "full": dict(),
    "no_hints": dict(hints=False),
    "no_link": dict(linking=False),
    "no_checks": dict(checks=False),
    "no_post": dict(postcheck=False),
}
DEFAULT_DOMAINS = "flight_accident,nba,fictional_character"


def load_questions(path: Path, domains: list[str], n: int, seed: int) -> list[dict]:
    data = [r for r in json.loads(path.read_text()) if r["graph"] in domains]
    data.sort(key=lambda r: (domains.index(r["graph"]), r["qid"]))
    if not n or n >= len(data):
        return data
    by = defaultdict(list)
    for r in data:
        by[r["graph"]].append(r)
    quota = {d: round(n * len(by[d]) / len(data)) for d in domains}
    quota[domains[-1]] += n - sum(quota.values())
    rng = random.Random(seed)
    return [q for d in domains for q in rng.sample(by[d], quota[d])]


def summarize(recs: list[dict], arms: list[str]) -> dict:
    qids = sorted({r["qid"] for r in recs})
    by = {(r["qid"], r["arm"]): r for r in recs}
    complete = [q for q in qids if all((q, a) in by for a in arms)]
    out: dict = {"n_questions": len(complete), "arms": {}}
    for a in arms:
        rs = [by[(q, a)] for q in complete]
        n = len(rs) or 1
        out["arms"][a] = {
            "ex": round(100 * sum(r["correct"] for r in rs) / n, 1),
            "ex_lenient": round(100 * sum(r["correct_lenient"] for r in rs) / n, 1),
            "per_domain": {d: round(100 * sum(r["correct"] for r in rs if r["graph"] == d)
                                    / max(1, sum(r["graph"] == d for r in rs)), 1)
                           for d in sorted({r["graph"] for r in rs})},
            "status": dict(Counter(r["status"] for r in rs)),
            "repaired": sum(r["repaired"] for r in rs),
            "llm_calls": sum(r["llm_calls"] for r in rs),
            "tokens_in": sum(r["usage"].get("in", 0) for r in rs),
            "llm_seconds": round(sum(r["llm_seconds"] for r in rs), 1),
        }
        if a != "baseline" and "baseline" in arms:
            b = sum(by[(q, a)]["correct"] and not by[(q, "baseline")]["correct"] for q in complete)
            c = sum(by[(q, "baseline")]["correct"] and not by[(q, a)]["correct"] for q in complete)
            out["arms"][a]["vs_baseline"] = {"gain_pts": round(100 * (b - c) / max(1, len(complete)), 1),
                                             "only_this": b, "only_baseline": c, "mcnemar_p": float(f"{mcnemar_exact(b, c):.3g}")}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", required=True, type=Path)
    ap.add_argument("--graphs", required=True, type=Path)
    ap.add_argument("--domains", default=DEFAULT_DOMAINS)
    ap.add_argument("--n", type=int, default=0, help="stratified sample size (0 = all questions)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--arms", default="baseline,full")
    ap.add_argument("--base-url")
    ap.add_argument("--model")
    ap.add_argument("--thinking", action="store_true")
    ap.add_argument("--out", type=Path, default=Path("eval/results"))
    ap.add_argument("--tag", default="run")
    ap.add_argument("--summary-only", action="store_true", help="recompute the summary from existing records")
    a = ap.parse_args()

    domains = a.domains.split(",")
    arms = a.arms.split(",")
    unknown = [x for x in arms if x not in ARMS]
    if unknown:
        ap.error(f"unknown arms {unknown}; choose from {sorted(ARMS)}")
    a.out.mkdir(parents=True, exist_ok=True)
    rec_path = a.out / f"{a.tag}.jsonl"
    recs = [json.loads(l) for l in rec_path.read_text().splitlines()] if rec_path.exists() else []
    done = {(r["qid"], r["arm"]) for r in recs}
    questions = load_questions(a.questions, domains, a.n, a.seed)

    if not a.summary_only:
        llm = OpenAICompatLLM(base_url=a.base_url, model=a.model, thinking=a.thinking)
        todo = [q for q in questions if any((q["qid"], arm) not in done for arm in arms)]
        print(f"{len(questions)} questions, {len(todo)} to do, arms={arms}, model={llm.model}", flush=True)
        ctxs: dict[str, GraphContext] = {}
        lenses: dict[tuple[str, str], RelateLens] = {}
        t0 = time.time()
        try:
            for k, q in enumerate(todo, 1):
                d = q["graph"]
                if d not in ctxs:
                    ctxs[d] = GraphContext.from_db(a.graphs / f"{d}.rl")
                gold = json.loads(q["answer_json"])
                marks = []
                for arm in arms:
                    if (q["qid"], arm) in done:
                        continue
                    if (d, arm) not in lenses:
                        lenses[(d, arm)] = RelateLens(a.graphs / f"{d}.rl", llm, context=ctxs[d], **ARMS[arm])
                    try:
                        ans = lenses[(d, arm)].ask(q["nl_question"])
                        rec = {"status": ans.status, "cypher": ans.cypher, "n_rows": len(ans.rows),
                               "correct": ans.status != "error" and rows_match(ans.rows, gold),
                               "correct_lenient": ans.status != "error" and rows_match_lenient(ans.rows, gold),
                               "repaired": ans.repaired, "attempts": [vars(x) for x in ans.attempts],
                               "llm_calls": ans.llm_calls, "usage": ans.usage, "llm_seconds": ans.llm_seconds,
                               "error": ans.error}
                    except Exception as exc:  # noqa: BLE001  (LLM unreachable etc.: skip, retry on resume)
                        print(f"  ! {arm} {q['qid']}: {type(exc).__name__}: {exc}", flush=True)
                        continue
                    rec.update(qid=q["qid"], graph=d, arm=arm, question=q["nl_question"], gold_cypher=q["gold_cypher"])
                    with rec_path.open("a") as f:
                        f.write(json.dumps(rec, default=str) + "\n")
                    recs.append(rec)
                    marks.append(f"{arm}={'✓' if rec['correct'] else '✗'}")
                rate = (time.time() - t0) / k
                print(f"[{k}/{len(todo)}] {d:20s} {' '.join(marks)}  (~{rate * (len(todo) - k) / 3600:.1f} h left)",
                      flush=True)
        finally:
            for lens in lenses.values():
                lens.close()

    summary = summarize([r for r in recs if r["arm"] in arms and r["qid"] in {q["qid"] for q in questions}], arms)
    summary.update(tag=a.tag, domains=domains, sample=a.n or "all", seed=a.seed)
    (a.out / f"{a.tag}_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
