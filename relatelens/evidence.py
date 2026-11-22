"""Evidence view: the small piece of the graph that connects a question's entities to its answer.

1. Seeds: nodes for the entities linked in the question plus the nodes named in the answer.
2. Local neighbourhood: breadth-first expansion from the seeds; hubs (high-degree nodes) are kept as nodes but not
   expanded further, so a node like "Marvel Universe" (degree 2,801) doesn't swallow the graph.
3. Personalized PageRank from the seeds (restart probability r = 0.5, as in HippoRAG 2) scores every node.
4. Prize-collecting Steiner tree (pcst_fast, GW pruning): node prizes from PPR (seeds get a large prize), edge costs
   that grow with endpoint degree, so the tree prefers specific connections over hubs. Relationship types used by
   the answer's Cypher are 5x cheaper, so the tree follows the query's own reasoning.

Needs the optional `evidence` extra: `pip install relatelens[evidence]` (numpy, pcst_fast).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from .context import GraphContext

RunFn = Callable[..., dict[str, Any]]

_PCST_OK: bool | None = None


def _pcst():
    """Import pcst_fast and check it once on a 4-node graph whose answer is known.

    Some prebuilt pcst_fast wheels (1.0.10 on Linux x86-64 with NumPy 2) return garbage instead of raising, which would
    silently produce a wrong evidence tree.
    """
    global _PCST_OK
    import numpy as np
    import pcst_fast

    if _PCST_OK is None:
        edges = np.array([[0, 1], [1, 2], [2, 3], [0, 3]], dtype=np.int64)
        nodes, kept = pcst_fast.pcst_fast(edges, np.array([10.0, 0.1, 0.1, 10.0]), np.array([1.0, 1.0, 1.0, 5.0]),
                                          -1, 1, "gw", 0)
        _PCST_OK = sorted(nodes.tolist()) == [0, 1, 2, 3] and sorted(kept.tolist()) == [0, 1, 2]
    if not _PCST_OK:
        raise RuntimeError("pcst_fast returns wrong results in this environment (a known problem with its prebuilt "
                           "Linux wheels and NumPy 2). Install NumPy < 2, or build it from source: "
                           "pip install --no-binary pcst_fast --force-reinstall pcst_fast")
    return pcst_fast


@dataclass
class Evidence:
    nodes: dict[str, tuple[str, str]]                 # element id -> (label, name)
    edges: list[tuple[str, str, str]]                 # (start id, relationship type, end id), real direction
    seeds: list[str] = field(default_factory=list)
    missing_seeds: list[str] = field(default_factory=list)  # seed names not connected in the explored neighbourhood

    def _n(self, i: str) -> str:
        lab, name = self.nodes[i]
        return f"({name}:{lab})"

    def triples(self) -> list[str]:
        return [f"{self._n(s)}-[:{t}]->{self._n(o)}" for s, t, o in self.edges]

    def to_mermaid(self) -> str:
        ids = {i: f"n{k}" for k, i in enumerate(self.nodes)}
        lines = ["graph LR"]
        for i, (lab, name) in self.nodes.items():
            label = f"{name}<br/><i>{lab}</i>".replace('"', "'")
            lines.append(f'  {ids[i]}["{label}"]' + (":::seed" if i in self.seeds else ""))
        lines += [f"  {ids[s]} -- {t} --> {ids[o]}" for s, t, o in self.edges]
        lines.append("  classDef seed stroke-width:3px")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"nodes": [{"id": i, "label": lab, "name": n, "seed": i in self.seeds} for i, (lab, n) in self.nodes.items()],
                "edges": [{"source": s, "type": t, "target": o} for s, t, o in self.edges],
                "missing_seeds": self.missing_seeds}


def _seed_ids(run: RunFn, named: list[tuple[str, str]], per_name: int = 3) -> tuple[dict[str, tuple[str, str]], list[str]]:
    ids: dict[str, tuple[str, str]] = {}
    for name, label in named:
        r = run(f"MATCH (n:`{label}`) WHERE n.name = $nm RETURN elementId(n) AS id LIMIT {per_name}", {"nm": name})
        for (i,) in r.get("rows", []):
            ids[i] = (label, name)
    return ids, [n for n, _ in named]


def neighbourhood(run: RunFn, seeds: dict[str, tuple[str, str]], hops: int = 2, hub_degree: int = 150,
                  max_edges: int = 20000) -> tuple[dict[str, tuple[str, str]], dict[str, int], set[tuple[str, str, str]]]:
    nodes = dict(seeds)
    degree: dict[str, int] = {}
    edges: set[tuple[str, str, str]] = set()
    frontier = list(seeds)
    for hop in range(hops):
        if not frontier or len(edges) >= max_edges:
            break
        r = run("MATCH (s)-[r]-(x) WHERE elementId(s) IN $ids "
                "RETURN elementId(s) AS s, type(r) AS t, elementId(startNode(r)) = elementId(s) AS out, "
                "elementId(x) AS x, labels(x)[0] AS l, x.name AS nm, COUNT { (x)--() } AS d "
                f"LIMIT {max_edges - len(edges)}", {"ids": frontier})
        nxt = []
        for s, t, out, x, lab, nm, d in r.get("rows", []):
            edges.add((s, t, x) if out else (x, t, s))
            degree[x] = d
            if x not in nodes:
                nodes[x] = (lab, str(nm) if nm is not None else x)
                if d <= hub_degree:
                    nxt.append(x)
        frontier = nxt
    return nodes, degree, edges


def personalized_pagerank(n: int, pairs: list[tuple[int, int]], seeds: list[int], restart: float = 0.5,
                          iters: int = 60) -> list[float]:
    import numpy as np

    deg = np.zeros(n)
    for a, b in pairs:
        deg[a] += 1
        deg[b] += 1
    src = np.array([a for a, b in pairs] + [b for a, b in pairs], dtype=int)
    dst = np.array([b for a, b in pairs] + [a for a, b in pairs], dtype=int)
    s = np.zeros(n)
    s[seeds] = 1.0 / len(seeds)
    p = s.copy()
    for _ in range(iters):
        spread = np.zeros(n)
        np.add.at(spread, dst, p[src] / np.maximum(deg[src], 1))
        p = restart * s + (1 - restart) * spread
    return p.tolist()


def _prune_leaves(edges: list[tuple[str, str, str]], terminals: set[str]) -> list[tuple[str, str, str]]:
    """Repeatedly drop non-terminal leaves: every leaf of an explanation tree should be a seed."""
    edges = list(edges)
    while True:
        deg: dict[str, int] = {}
        for s_, _t, o_ in edges:
            deg[s_] = deg.get(s_, 0) + 1
            deg[o_] = deg.get(o_, 0) + 1
        leaves = {v for v, d in deg.items() if d == 1 and v not in terminals}
        if not leaves:
            return edges
        edges = [e for e in edges if e[0] not in leaves and e[2] not in leaves]


def explain(run: RunFn, ctx: GraphContext, question_entities: list[tuple[str, str]], answer_rows: list[list[Any]],
            *, cypher: str = "", max_answer_rows: int = 10, max_edges_shown: int = 40, hub_degree: int = 150,
            other_prize: float = 0.3, query_type_discount: float = 0.2) -> Evidence:
    import numpy as np

    pcst_fast = _pcst()
    named = list(dict.fromkeys(question_entities))
    for row in answer_rows[:max_answer_rows]:
        for c in row:
            if isinstance(c, str):
                named += [(c, lab) for lab, names in ctx.name_sets.items() if c in names and (c, lab) not in named]
    seeds, seed_names = _seed_ids(run, named)
    if not seeds:
        return Evidence({}, [], [], seed_names)
    nodes, degree, edges = neighbourhood(run, seeds, hub_degree=hub_degree)
    idx = {i: k for k, i in enumerate(nodes)}
    elist = sorted(edges)
    pairs = [(idx[s], idx[o]) for s, _t, o in elist]
    seed_idx = [idx[i] for i in seeds]
    if not pairs:
        return Evidence({i: nodes[i] for i in seeds}, [], list(seeds), [])
    ppr = personalized_pagerank(len(nodes), pairs, seed_idx)
    top = max(ppr) or 1.0
    prizes = np.array([other_prize * p / top for p in ppr])
    prizes[seed_idx] = 10.0
    used = {t for grp in re.findall(r"\[\s*\w*\s*:\s*([\w|:`]+)", cypher) for t in re.split(r"[|:`]+", grp) if t}
    costs = np.array([(0.05 + 0.05 * (math.log1p(degree.get(s, 1)) + math.log1p(degree.get(o, 1))))
                      * (query_type_discount if t in used else 1.0) for s, t, o in elist])
    keep_nodes, keep_edges = pcst_fast.pcst_fast(np.array(pairs, dtype=np.int64), prizes, costs, -1, 1, "gw", 0)
    kept_edges = _prune_leaves([elist[e] for e in keep_edges], set(seeds))[:max_edges_shown]
    ids = list(nodes)
    kept = ({s for s, _t, o in kept_edges} | {o for s, _t, o in kept_edges}) or {ids[k] for k in keep_nodes}
    missing = sorted({seeds[i][1] for i in seeds if i not in kept})
    return Evidence({i: nodes[i] for i in kept}, kept_edges, [i for i in seeds if i in kept], missing)
