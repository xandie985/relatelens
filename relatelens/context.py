"""Graph context: everything RelateLens learns from the live database before generating Cypher.

Built once per database by introspection (no hand-written schema needed):
- schema: labels, typed properties, relationship types with their (subject, object) label pairs
- name index: exact entity names per label, for linking question mentions
- categorical values: string properties with few distinct values
- example edges: real edges per relationship type, so direction is unambiguous to the model
- duplicate names: labels whose `name` is not unique (grouping by name would merge nodes)
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import relate

ENUM_MAX = 25
SKIP_ENUM_PROPS = {"name", "eid", "description", "aliases"}


def simple_type(gql_type: str) -> str:
    """'LIST<STRING NOT NULL> NOT NULL' -> 'list[str]', 'FLOAT NOT NULL' -> 'float'."""
    t = gql_type.replace(" NOT NULL", "").strip().upper()
    m = re.fullmatch(r"LIST<(.+)>", t)
    if m:
        return f"list[{simple_type(m.group(1))}]"
    return {"STRING": "str", "INTEGER": "int", "FLOAT": "float", "BOOLEAN": "bool", "DATE": "date",
            "LOCAL DATETIME": "datetime", "ZONED DATETIME": "datetime", "DURATION": "duration",
            "POINT": "point"}.get(t, t.lower())


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower())).strip()


@dataclass
class GraphContext:
    path: str
    node_props: dict[str, dict[str, str]]
    rel_props: dict[str, dict[str, str]]
    rel_pairs: dict[str, set[tuple[str, str]]]
    names_by_label: dict[str, list[str]] = field(default_factory=dict)
    enums: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    edge_examples: dict[str, list[tuple[str, str, str, str]]] = field(default_factory=dict)
    dup_names: dict[str, tuple[int, int]] = field(default_factory=dict)
    rel_cardinality: dict[str, str] = field(default_factory=dict)
    name_key: str = "name"

    def __post_init__(self) -> None:
        self.name_sets = {lab: set(v) for lab, v in self.names_by_label.items()}
        self.dup_name_sets = {lab: {n for n, k in Counter(v).items() if k > 1} for lab, v in self.names_by_label.items()}
        self.name_index: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for lab, names in self.names_by_label.items():
            for nm in names:
                self.name_index[norm(nm)].add((nm, lab))
        self.norm_names = sorted(self.name_index)

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_db(cls, path: str | Path, *, examples: bool = True) -> "GraphContext":
        db = relate.connect(str(path), read_only=True)
        try:
            return cls._build(db, str(path), examples)
        finally:
            db.close()

    @classmethod
    def _build(cls, db: Any, path: str, examples: bool) -> "GraphContext":
        rows = lambda q: [list(r.values()) for r in db.execute(q).fetchall()]  # noqa: E731
        labels = [v[0] for v in rows("CALL db.labels()")]
        node_props: dict[str, dict[str, str]] = {lab: {} for lab in labels}
        for _nt, labs, prop, types, _mand in rows("CALL db.schema.nodeTypeProperties()"):
            if prop is None:
                continue
            for lab in labs:
                node_props.setdefault(lab, {})[prop] = simple_type(types[0]) if types else "any"
        rel_props: dict[str, dict[str, str]] = {t[0]: {} for t in rows("CALL db.relationshipTypes()")}
        for rt, prop, types, _mand in rows("CALL db.schema.relTypeProperties()"):
            if prop is None:
                continue
            rel_props.setdefault(rt.strip("[:]"), {})[prop] = simple_type(types[0]) if types else "any"
        rel_pairs: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for s, t, o in rows("MATCH (a)-[r]->(b) RETURN DISTINCT labels(a)[0] AS s, type(r) AS t, labels(b)[0] AS o"):
            rel_pairs[t].add((s, o))

        names_by_label: dict[str, list[str]] = defaultdict(list)
        for lab, nm in rows("MATCH (n) WHERE n.name IS NOT NULL RETURN labels(n)[0] AS l, n.name AS nm"):
            names_by_label[lab].append(str(nm))

        enums: dict[tuple[str, str], list[str]] = {}
        for lab, props in node_props.items():
            for p, t in props.items():
                if p in SKIP_ENUM_PROPS or t not in ("str", "list[str]"):
                    continue
                unwind = "UNWIND n.{p} AS v" if t == "list[str]" else "WITH n.{p} AS v"
                q = (f"MATCH (n:{lab}) WHERE n.{p} IS NOT NULL " + unwind.format(p=p)
                     + f" RETURN DISTINCT v LIMIT {ENUM_MAX + 1}")
                vals = [v[0] for v in rows(q)]
                if 0 < len(vals) <= ENUM_MAX:
                    enums[(lab, p)] = sorted(map(str, vals))
        for rt, props in rel_props.items():
            for p, t in props.items():
                if t != "str":
                    continue
                vals = [v[0] for v in rows(
                    f"MATCH ()-[r:{rt}]->() WHERE r.{p} IS NOT NULL RETURN DISTINCT r.{p} AS v LIMIT {ENUM_MAX + 1}")]
                if 0 < len(vals) <= ENUM_MAX:
                    enums[(rt, p)] = sorted(map(str, vals))

        edge_examples: dict[str, list[tuple[str, str, str, str]]] = {}
        rel_cardinality: dict[str, str] = {}
        if examples:
            deg: Counter[str] = Counter()
            for nm, d in rows("MATCH (n)-[r]-() WHERE n.name IS NOT NULL RETURN n.name AS nm, count(r) AS d"):
                deg[str(nm)] += d
            for rt, pairs in rel_pairs.items():
                for sl, ol in sorted(pairs):
                    found = rows(f"MATCH (a:{sl})-[:{rt}]->(b:{ol}) WHERE a.name IS NOT NULL AND b.name IS NOT NULL "
                                 f"RETURN a.name AS a, b.name AS b LIMIT 5000")
                    cand = sorted({(str(a), str(b)) for a, b in found if a != b}, key=lambda ab: -(deg[ab[0]] + deg[ab[1]]))
                    k = 2 if sl == ol else 1  # same-label relationships are where direction is ambiguous
                    edge_examples.setdefault(rt, []).extend((sl, a, ol, b) for a, b in cand[:k])
                if len(pairs) == 1:
                    sl, ol = next(iter(pairs))
                    if sl == ol:
                        mo = rows(f"MATCH (a:{sl})-[:{rt}]->(b:{ol}) WITH a, count(b) AS c RETURN avg(c), max(c)")
                        mi = rows(f"MATCH (a:{sl})-[:{rt}]->(b:{ol}) WITH b, count(a) AS c RETURN avg(c), max(c)")
                        avg_out, max_out = (float(mo[0][0] or 0), int(mo[0][1] or 0)) if mo else (0.0, 0)
                        avg_in, max_in = (float(mi[0][0] or 0), int(mi[0][1] or 0)) if mi else (0.0, 0)
                        if max_out == 1 and max_in >= 2:
                            rel_cardinality[rt] = f"many-to-one (each :{sl} has at most 1 outgoing :{rt})"
                        elif max_in == 1 and max_out >= 2:
                            rel_cardinality[rt] = f"one-to-many (each :{ol} has at most 1 incoming :{rt})"
                        elif 0 < avg_out < 1.1 and avg_in >= 1.4 and max_in >= 5:
                            rel_cardinality[rt] = (
                                f"mostly many-to-one (avg {avg_out:.2f} outgoing vs up to {max_in} incoming per :{sl})"
                            )
                        elif 0 < avg_in < 1.1 and avg_out >= 1.4 and max_out >= 5:
                            rel_cardinality[rt] = (
                                f"mostly one-to-many (up to {max_out} outgoing vs avg {avg_in:.2f} incoming per :{ol})"
                            )

        dup_names = {}
        for lab, names in names_by_label.items():
            shared = {n: k for n, k in Counter(names).items() if k > 1}
            if shared:
                dup_names[lab] = (len(shared), sum(shared.values()))

        return cls(path=path, node_props=node_props, rel_props=rel_props, rel_pairs=dict(rel_pairs),
                   names_by_label=dict(names_by_label), enums=enums, edge_examples=edge_examples,
                   dup_names=dup_names, rel_cardinality=rel_cardinality)

    # ------------------------------------------------------------------ prompt text
    def schema_text(self) -> str:
        out = ["Node labels and properties:"]
        for lab, props in self.node_props.items():
            ps = ", ".join(f"{k}: {v}" for k, v in props.items())
            out.append(f"(:{lab}{' {' + ps + '}' if ps else ''})")
        out.append("Relationships (direction matters):")
        for rt, pairs in self.rel_pairs.items():
            ps = ", ".join(f"{k}: {v}" for k, v in self.rel_props.get(rt, {}).items())
            for s, o in sorted(pairs):
                out.append(f"(:{s})-[:{rt}{' {' + ps + '}' if ps else ''}]->(:{o})")
        return "\n".join(out)

    def hints_text(self) -> str:
        out = []
        if self.edge_examples:
            out.append("Real example edges from this graph (read each as: subject <relationship> object):")
            for rt, exs in self.edge_examples.items():
                for sl, a, ol, b in exs:
                    out.append(f"- (:{sl} {{name: {a!r}}})-[:{rt}]->(:{ol} {{name: {b!r}}})   i.e. {a} {rt} {b}")
        if self.rel_cardinality:
            out.append("Same-label edge cardinality: " + "; ".join(
                f":{rt} is {desc}" for rt, desc in sorted(self.rel_cardinality.items())))
        interval_rels = [
            f":{rt} ({s_p}, {e_p})"
            for rt, props in sorted(self.rel_props.items())
            for s_p, e_p in (("start_year", "end_year"), ("start_date", "end_date"))
            if s_p in props and e_p in props
        ]
        if interval_rels:
            out.append("Temporal intervals on " + ", ".join(interval_rels) +
                       ": 'current'/'currently' means start property IS NOT NULL AND end property IS NULL.")
        if self.dup_names:
            out.append("Names are NOT unique for some labels: " + "; ".join(
                f":{lab} has {k} names shared by {n} different nodes" for lab, (k, n) in self.dup_names.items())
                + ". Group, count and de-duplicate by node (e.g. WITH DISTINCT n / WITH n, count(...)), never by name; "
                  "use count(DISTINCT x) when paths can repeat.")
        return "\n".join(out)
