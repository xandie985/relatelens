#!/usr/bin/env python3
"""Export a Relate database to a Cypher script that recreates it (e.g. for the browser demo).

    python scripts/export_cypher.py graph.rl demo/data/nba.cypher.gz [--key eid] [--drop aliases]

Nodes are matched up by a unique key property (default `eid`) while relationships are created.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path

import relate


def lit(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return "null" if math.isnan(v) or math.isinf(v) else repr(v)
    if isinstance(v, dt.datetime):
        return f"datetime('{v.isoformat()}')"
    if isinstance(v, dt.date):
        return f"date('{v.isoformat()}')"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(lit(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"`{k}`: {lit(x)}" for k, x in v.items()) + "}"
    if hasattr(v, "isoformat"):
        return f"date('{v.isoformat()}')"
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("out", type=Path)
    ap.add_argument("--key", default="eid", help="unique node property used to connect relationships")
    ap.add_argument("--drop", default="", help="comma-separated properties to leave out")
    ap.add_argument("--batch", type=int, default=200)
    a = ap.parse_args()
    drop = {x for x in a.drop.split(",") if x}

    db = relate.connect(a.db, read_only=True)
    lines: list[str] = []
    labels = [list(r.values())[0] for r in db.execute("CALL db.labels()").fetchall()]
    for lab in labels:
        lines.append(f"CREATE INDEX IF NOT EXISTS FOR (n:`{lab}`) ON (n.`{a.key}`);")
    by_label: dict[str, list[dict]] = defaultdict(list)
    for rec in db.execute("MATCH (n) RETURN labels(n)[0] AS l, properties(n) AS p").fetchall():
        by_label[rec["l"]].append({k: v for k, v in rec["p"].items() if k not in drop})
    n_nodes = 0
    for lab, rows in by_label.items():
        for i in range(0, len(rows), a.batch):
            chunk = rows[i:i + a.batch]
            lines.append(f"UNWIND {lit(chunk)} AS row CREATE (n:`{lab}`) SET n = row;")
            n_nodes += len(chunk)
    rels: dict[tuple[str, str, str], list] = defaultdict(list)
    for rec in db.execute(f"MATCH (a)-[r]->(b) RETURN labels(a)[0] AS sl, type(r) AS t, labels(b)[0] AS ol, "
                          f"a.`{a.key}` AS s, b.`{a.key}` AS o, properties(r) AS p").fetchall():
        rels[(rec["sl"], rec["t"], rec["ol"])].append([rec["s"], rec["o"], rec["p"]])
    n_rels = 0
    for (sl, t, ol), rows in rels.items():
        for i in range(0, len(rows), a.batch * 2):
            chunk = rows[i:i + a.batch * 2]
            lines.append(f"UNWIND {lit(chunk)} AS r MATCH (a:`{sl}` {{`{a.key}`: r[0]}}), (b:`{ol}` {{`{a.key}`: r[1]}}) "
                         f"CREATE (a)-[x:`{t}`]->(b) SET x = r[2];")
            n_rels += len(chunk)
    db.close()
    text = "\n".join(lines) + "\n"
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.out.suffix == ".gz":
        a.out.write_bytes(gzip.compress(text.encode(), 9))
    else:
        a.out.write_text(text)
    print(json.dumps({"nodes": n_nodes, "relationships": n_rels, "statements": len(lines),
                      "bytes": a.out.stat().st_size}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
