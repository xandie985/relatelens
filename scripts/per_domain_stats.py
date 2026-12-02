#!/usr/bin/env python3
"""Per-domain paired stats with CIs for a baseline-vs-full run."""
from __future__ import annotations

import json
import math
import random
from collections import defaultdict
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


def boot(pairs, iters=20000, seed=7):
    rng = random.Random(seed)
    n = len(pairs)
    g = sorted(sum(b - a for a, b in (pairs[rng.randrange(n)] for _ in range(n))) / n for _ in range(iters))
    return g[int(0.025 * iters)], g[int(0.975 * iters)]


p = Path("eval/results/qwen27b_dryrun200.jsonl")
recs = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
by: dict[str, dict] = defaultdict(dict)
for r in recs:
    by[r["qid"]][r["arm"]] = r
qids = [q for q, d in by.items() if {"baseline", "full"} <= set(d)]
dom = defaultdict(list)
for q in qids:
    dom[by[q]["baseline"]["graph"]].append(q)

print("| domain | n | baseline | full | gain | discordant (f/c) | McNemar p | 95% CI gain |")
print("|---|---:|---:|---:|---:|---:|---:|---|")
for g, qs in sorted(dom.items()):
    n = len(qs)
    a = sum(int(by[q]["baseline"]["correct"]) for q in qs)
    f = sum(int(by[q]["full"]["correct"]) for q in qs)
    b = sum(1 for q in qs if by[q]["full"]["correct"] and not by[q]["baseline"]["correct"])
    c = sum(1 for q in qs if by[q]["baseline"]["correct"] and not by[q]["full"]["correct"])
    lo, hi = boot([(int(by[q]["baseline"]["correct"]), int(by[q]["full"]["correct"])) for q in qs])
    print(f"| {g} | {n} | {100*a/n:.1f}% | {100*f/n:.1f}% | {100*(f-a)/n:+.1f} | {b}/{c} | {mcnemar(b,c):.2g} | [{100*lo:+.1f}, {100*hi:+.1f}] |")
n = len(qids)
a = sum(int(by[q]["baseline"]["correct"]) for q in qids)
f = sum(int(by[q]["full"]["correct"]) for q in qids)
b = sum(1 for q in qids if by[q]["full"]["correct"] and not by[q]["baseline"]["correct"])
c = sum(1 for q in qids if by[q]["baseline"]["correct"] and not by[q]["full"]["correct"])
lo, hi = boot([(int(by[q]["baseline"]["correct"]), int(by[q]["full"]["correct"])) for q in qids])
print(f"| **all** | {n} | {100*a/n:.1f}% | {100*f/n:.1f}% | {100*(f-a)/n:+.1f} | {b}/{c} | {mcnemar(b,c):.2g} | [{100*lo:+.1f}, {100*hi:+.1f}] |")

print()
for g, qs in sorted(dom.items()):
    n = len(qs)
    for arm in ("baseline", "full"):
        k = sum(int(by[q][arm]["correct"]) for q in qs)
        l, h = wilson(k, n)
        print(f"{g:20s} {arm:8s} {k}/{n} = {100*k/n:5.1f}%  Wilson [{100*l:.1f}, {100*h:.1f}]")
