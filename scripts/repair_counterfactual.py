#!/usr/bin/env python3
"""What did each repair actually change? Re-runs the first (pre-repair) query of every repaired answer and scores it.

    python scripts/repair_counterfactual.py --questions test.json --graphs graphs/ \
        --records eval/results/qwen27b_all844.jsonl

"Correct after repair" is not the same as "gained by repair": the first query may already have been right.
For each kind of issue that triggered the first repair, this prints how many original queries were already correct,
how many repairs fixed a wrong answer, and how many broke a right one.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from relatelens.runner import Runner
from relatelens.scoring import rows_match


def kind(issue: str) -> str:
    if issue.startswith("MATCH clause"):
        return "disconnected MATCH"
    if "03N90" in issue:
        return "EXPLAIN cross product"
    if issue.startswith("EXPLAIN failed"):
        return "EXPLAIN syntax error"
    if issue.startswith("RETURN"):
        return "name grouping (result)"
    if "returns no rows, but with" in issue:
        return "direction (result)"
    if issue.startswith("No :"):
        return "unknown name/value"
    return "unknown schema element"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", required=True, type=Path)
    ap.add_argument("--graphs", required=True, type=Path)
    ap.add_argument("--records", required=True, type=Path)
    ap.add_argument("--arm", default="full")
    a = ap.parse_args()
    gold = {q["qid"]: json.loads(q["answer_json"]) for q in json.loads(a.questions.read_text())}
    runners: dict[str, Runner] = {}
    stats: Counter = Counter()
    for line in a.records.read_text().splitlines():
        r = json.loads(line)
        if r["arm"] != a.arm or not r["repaired"]:
            continue
        k = kind(r["attempts"][0]["issues"][0])
        if r["graph"] not in runners:
            runners[r["graph"]] = Runner(str(a.graphs / f"{r['graph']}.rl"))
        res = runners[r["graph"]].run(r["attempts"][0]["cypher"])
        first_ok = bool(res["ok"] and rows_match(res["rows"], gold[r["qid"]]))
        stats[(k, "n")] += 1
        stats[(k, "already")] += first_ok
        stats[(k, "fixed")] += r["correct"] and not first_ok
        stats[(k, "broke")] += first_ok and not r["correct"]
    for rn in runners.values():
        rn.close()
    print(f"{'first issue':24s} {'repairs':>7s} {'already ok':>10s} {'fixed':>6s} {'broke':>6s} {'net':>5s}")
    for k in sorted({k for k, _ in stats}):
        s = {f: stats[(k, f)] for f in ("n", "already", "fixed", "broke")}
        print(f"{k:24s} {s['n']:7d} {s['already']:10d} {s['fixed']:6d} {s['broke']:6d} {s['fixed'] - s['broke']:+5d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
