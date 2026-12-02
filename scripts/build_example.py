#!/usr/bin/env python3
"""Build the example graph used in the Quickstart: the CypherBench NBA graph as a local Relate file.

    python scripts/build_example.py            # -> examples/nba.rl
    python scripts/build_example.py out.rl

Reads `demo/data/nba.cypher.gz` (a Cypher export of the graph, one statement per line) and runs it into a new
database. Takes a few seconds. The repository already ships the result (examples/nba.rl); use --force to rebuild it.
"""
from __future__ import annotations

import argparse
import gzip
import json
import time
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", type=Path, default=ROOT / "examples" / "nba.rl")
    ap.add_argument("--script", type=Path, default=ROOT / "demo" / "data" / "nba.cypher.gz")
    ap.add_argument("--force", action="store_true", help="overwrite an existing file")
    a = ap.parse_args()
    if a.out.exists():
        if not a.force:
            print(f"{a.out} already exists (use --force to rebuild)")
            return 0
        a.out.unlink()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    statements = [s for s in gzip.decompress(a.script.read_bytes()).decode().splitlines() if s.strip()]
    db = relate.connect(str(a.out))
    for s in statements:
        db.execute(s.rstrip().rstrip(";"))
    nodes = list(db.execute("MATCH (n) RETURN count(n)").fetchall()[0].values())[0]
    rels = list(db.execute("MATCH ()-[r]->() RETURN count(r)").fetchall()[0].values())[0]
    db.close()
    print(json.dumps({"out": str(a.out), "nodes": nodes, "relationships": rels, "seconds": round(time.time() - t0, 1)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
