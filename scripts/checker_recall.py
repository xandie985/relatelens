#!/usr/bin/env python3
"""Checker recall: inject one known defect into each gold query, measure detection.

The 0-false-positive result on gold queries is half the story. This measures the other half:
does the checker catch the defects the repair loop is meant to fix?

    python scripts/checker_recall.py --questions test.json --graphs graphs/

Defects (one per gold query, deterministic, only when applicable):
  direction       reverse a directed relationship arrow
  unknown_label   replace a node label with one that does not exist
  unknown_rel     replace a relationship type with one that does not exist
  unknown_prop    replace a property name with one that does not exist
  bad_name        replace a string literal with a plausible but absent value

Scope note: a *valid but semantically wrong* label (e.g. :Award instead of :Conference) is a model
reasoning error, not a schema error; the static checker cannot and should not catch it. Those are
reported separately as `semantic_label` and excluded from recall.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from relatelens import GraphContext, RelateLens

STR = re.compile(r"'(?:[^'\\]|\\.)*'")
REL_RIGHT = re.compile(r"-\[([^\]]*)\]->")
REL_LEFT = re.compile(r"<-\[([^\]]*)\]-")


def flip_direction(q: str) -> str | None:
    m = REL_RIGHT.search(q)
    if m:
        return q[: m.start()] + f"<-[" + m.group(1) + "]-" + q[m.end():]
    m = REL_LEFT.search(q)
    if m:
        return q[: m.start()] + f"-[" + m.group(1) + "]->" + q[m.end():]
    return None


def _label_tokens(q: str) -> list[str]:
    return [t for t in re.findall(r":(\w+)", q)]


def unknown_label(q: str, labels: set[str]) -> str | None:
    for lab in sorted(set(_label_tokens(q)), key=len, reverse=True):
        if lab in labels:
            return q.replace(f":{lab}", ":ZZZ_NOT_A_LABEL", 1)
    return None


def semantic_label(q: str, labels: list[str]) -> str | None:
    for lab in sorted(set(_label_tokens(q)), key=len, reverse=True):
        if lab in labels:
            for alt in labels:
                if alt != lab:
                    return q.replace(f":{lab}", f":{alt}", 1)
    return None


def unknown_rel(q: str, rels: set[str]) -> str | None:
    for rel in sorted(set(re.findall(r"\[[^\]]*:([\w|]+)", q)), key=len, reverse=True):
        if rel in rels:
            return q.replace(f":{rel}", ":ZZZ_NOT_A_REL", 1)
    return None


def unknown_prop(q: str, props: set[str]) -> str | None:
    for prop in sorted(set(re.findall(r"\.(\w+)", q)), key=len, reverse=True):
        if prop in props:
            return q.replace(f".{prop}", ".zzz_not_a_prop", 1)
    return None


def flipped_rel(q: str) -> str | None:
    m = REL_RIGHT.search(q) or REL_LEFT.search(q)
    if not m:
        return None
    t = re.search(r":(\w+)", m.group(1))
    return t.group(1) if t else None


def bad_name(q: str) -> str | None:
    ms = list(STR.finditer(q))
    if not ms:
        return None
    m = ms[0]
    return q[: m.start()] + "'ZZZ Not A Real Name'" + q[m.end():]


SCHEMA_DEFECTS = (
    ("direction", flip_direction, ()),
    ("unknown_label", unknown_label, None),  # labels passed per-graph
    ("unknown_rel", unknown_rel, None),
    ("unknown_prop", unknown_prop, None),
    ("bad_name", bad_name, ()),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", required=True, type=Path)
    ap.add_argument("--graphs", required=True, type=Path)
    ap.add_argument("--domains", default="nba,flight_accident,fictional_character")
    ap.add_argument("--limit", type=int, default=0, help="per-domain cap; 0 = all")
    a = ap.parse_args()

    qs = json.loads(a.questions.read_text())
    domains = [d.strip() for d in a.domains.split(",")]
    stats = Counter()
    misses = []
    dir_stratum = Counter()

    for d in domains:
        ctx = GraphContext.from_db(str(a.graphs / f"{d}.rl"), examples=False)
        labels = list(ctx.node_props)
        label_set = set(labels)
        rels = set(ctx.rel_props)
        props = {p for ps in list(ctx.node_props.values()) + list(ctx.rel_props.values()) for p in ps}
        dq = [q for q in qs if q["graph"] == d]
        if a.limit:
            dq = dq[: a.limit]
        with RelateLens(str(a.graphs / f"{d}.rl"), llm=None, context=ctx) as lens:
            for q in dq:
                gold = q["gold_cypher"]
                for name, fn, extra in SCHEMA_DEFECTS:
                    if name == "unknown_label":
                        bad = fn(gold, label_set)
                    elif name == "unknown_rel":
                        bad = fn(gold, rels)
                    elif name == "unknown_prop":
                        bad = fn(gold, props)
                    else:
                        bad = fn(gold, *extra)
                    if bad is None:
                        continue
                    stats[(name, "applicable")] += 1
                    detected = bool(lens.check(bad))
                    if detected:
                        stats[(name, "detected")] += 1
                    elif len(misses) < 12:
                        misses.append((d, name, q["qid"], bad))
                    if name == "direction":
                        rt = flipped_rel(gold)
                        pairs = ctx.rel_pairs.get(rt, set()) if rt else set()
                        same = len({s for s, _ in pairs}) == 1 and len(pairs) == 1
                        stratum = "same_label" if same else "cross_label"
                        dir_stratum[(stratum, "n")] += 1
                        dir_stratum[(stratum, "det")] += detected
                # out-of-scope control: valid-but-wrong label
                sem = semantic_label(gold, labels)
                if sem is not None:
                    stats[("semantic_label", "applicable")] += 1
                    if lens.check(sem):
                        stats[("semantic_label", "detected")] += 1

    print(f"{'defect':16s} {'applicable':>10s} {'detected':>8s} {'recall':>7s}")
    for name, _, _ in SCHEMA_DEFECTS:
        app, det = stats[(name, "applicable")], stats[(name, "detected")]
        print(f"{name:16s} {app:10d} {det:8d} {100*det/app if app else float('nan'):6.1f}%")
    tot = sum(stats[(n, "applicable")] for n, _, _ in SCHEMA_DEFECTS)
    det = sum(stats[(n, "detected")] for n, _, _ in SCHEMA_DEFECTS)
    print(f"{'OVERALL':16s} {tot:10d} {det:8d} {100*det/tot:6.1f}%")
    sa, sd = stats[("semantic_label", "applicable")], stats[("semantic_label", "detected")]
    print(f"\nout of scope: semantic_label {sd}/{sa} = {100*sd/sa if sa else float('nan'):.1f}% "
          f"(valid but wrong label; not a checker target)")
    print("direction by edge shape:")
    for s in ("cross_label", "same_label"):
        dn, dd = dir_stratum[(s, "n")], dir_stratum[(s, "det")]
        print(f"  {s:12s} {dd}/{dn} = {100*dd/dn if dn else float('nan'):.1f}%")
    print("\nundetected examples:")
    for d, name, qid, bad in misses:
        print(f"  [{d}] {name} {qid}\n    {bad[:180]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
