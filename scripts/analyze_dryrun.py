#!/usr/bin/env python3
"""Analyze a paired baseline-vs-full eval run: 2x2, per-domain, repair yield, FP/FN, cost.

    python scripts/analyze_dryrun.py --records eval/results/qwen27b_dryrun200.jsonl
"""
from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from math import comb
from pathlib import Path


def mcnemar(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n)


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def boot_gain(pairs, iters: int = 50000, seed: int = 1):
    rng = random.Random(seed)
    n = len(pairs)
    g = []
    for _ in range(iters):
        s = [pairs[rng.randrange(n)] for _ in range(n)]
        g.append(sum(b - a for a, b in s) / n)
    g.sort()
    return g[int(0.025 * iters)], g[int(0.975 * iters)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", required=True, type=Path)
    a = ap.parse_args()

    recs = [json.loads(l) for l in a.records.read_text().splitlines() if l.strip()]
    by: dict[str, dict] = defaultdict(dict)
    for r in recs:
        by[r["qid"]][r["arm"]] = r
    qids = [q for q, d in by.items() if {"baseline", "full"} <= set(d)]
    n = len(qids)

    ba = sum(int(by[q]["baseline"]["correct"]) for q in qids)
    fu = sum(int(by[q]["full"]["correct"]) for q in qids)
    b = [q for q in qids if by[q]["full"]["correct"] and not by[q]["baseline"]["correct"]]
    c = [q for q in qids if by[q]["baseline"]["correct"] and not by[q]["full"]["correct"]]
    both = sum(1 for q in qids if by[q]["baseline"]["correct"] and by[q]["full"]["correct"])
    neither = sum(1 for q in qids if not by[q]["baseline"]["correct"] and not by[q]["full"]["correct"])
    lo, hi = boot_gain([(int(by[q]["baseline"]["correct"]), int(by[q]["full"]["correct"])) for q in qids])

    print(f"=== {a.records.name}: {n} paired questions ===")
    print(f"baseline {ba}/{n} = {100*ba/n:.1f}%   full {fu}/{n} = {100*fu/n:.1f}%   gain {100*(fu-ba)/n:+.1f} pp")
    print(f"discordant: full-only={len(b)}, baseline-only={len(c)}; exact McNemar p={mcnemar(len(b), len(c)):.3g}")
    print(f"paired bootstrap 95% CI [{100*lo:+.1f}, {100*hi:+.1f}] pp")
    for lab, k in (("baseline", ba), ("full", fu)):
        l, h = wilson(k, n)
        print(f"  {lab} Wilson 95% CI [{100*l:.1f}, {100*h:.1f}]%")
    print(f"2x2: both={both}, full-only={len(b)}, baseline-only={len(c)}, neither={neither}")

    print("\n=== per domain ===")
    dom = defaultdict(lambda: [0, 0, 0])
    for q in qids:
        g = by[q]["baseline"]["graph"]
        dom[g][0] += int(by[q]["baseline"]["correct"])
        dom[g][1] += int(by[q]["full"]["correct"])
        dom[g][2] += 1
    for g, (x, y, nn) in sorted(dom.items()):
        bb = sum(1 for q in qids if by[q]["baseline"]["graph"] == g and by[q]["full"]["correct"] and not by[q]["baseline"]["correct"])
        cc = sum(1 for q in qids if by[q]["baseline"]["graph"] == g and by[q]["baseline"]["correct"] and not by[q]["full"]["correct"])
        print(f"  {g:20s} {x}/{nn} -> {y}/{nn}  ({100*(y-x)/nn:+.1f} pp, {bb}/{cc}, p={mcnemar(bb,cc):.3g})")

    print("\n=== status ===")
    for arm in ("baseline", "full"):
        print(f"  {arm:8s} {dict(Counter(by[q][arm]['status'] for q in qids))}")

    print("\n=== repairs ===")
    rep = [q for q in qids if by[q]["full"]["repaired"]]
    print(f"  repaired: {len(rep)}/{n}")
    print(f"  repaired and correct: {sum(1 for q in rep if by[q]['full']['correct'])}")
    print(f"  repaired and wrong:   {sum(1 for q in rep if not by[q]['full']['correct'])}")

    print("\n=== full-only wins (baseline wrong -> full right) ===")
    print(f"  total {len(b)}: via repair {sum(1 for q in b if by[q]['full']['repaired'])}, first-shot {sum(1 for q in b if not by[q]['full']['repaired'])}")
    print("  baseline status:", dict(Counter(by[q]["baseline"]["status"] for q in b)))

    print("\n=== false-positive repairs (baseline right -> full wrong) ===")
    for q in c:
        r = by[q]["full"]
        print(f"  - {q} [{r['graph']}] status={r['status']} repaired={r['repaired']}")
        print(f"    Q: {r['question'][:150]}")
        if r.get("error"):
            print(f"    error: {r['error'][:200]}")
    if not c:
        print("  none")

    print("\n=== cost / latency ===")
    for arm in ("baseline", "full"):
        secs = [by[q][arm]["llm_seconds"] for q in qids]
        calls = [by[q][arm]["llm_calls"] for q in qids]
        tin = [by[q][arm]["usage"]["in"] for q in qids]
        tout = [by[q][arm]["usage"]["out"] for q in qids]
        print(f"  {arm:8s} mean {sum(secs)/n:6.2f}s/q  total {sum(secs)/60:7.1f} min  calls {sum(calls):4d}  tokens in/out {sum(tin):7d}/{sum(tout):6d}  mean calls/q {sum(calls)/n:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
