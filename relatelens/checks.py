"""Pre-execution checks for generated Cypher.

Each check returns human-readable issues that are fed back to the model for repair. All checks are
static (no execution) except `explain_issues`, which reads Relate's EXPLAIN errors and notifications.
Validated to raise no issue on any of the 844 CypherBench test gold queries.
"""
from __future__ import annotations

import re

from .context import GraphContext

_STR = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_CLAUSES = re.compile(r"\b(OPTIONAL\s+MATCH|MATCH|WITH|UNWIND|RETURN|WHERE|ORDER\s+BY|SKIP|LIMIT)\b", re.I)
_AGG = re.compile(r"\b(count|sum|avg|min|max|collect|stdev|percentile\w*)\s*\(", re.I)
_REL_PATTERN = re.compile(
    r"\(\s*(\w*)\s*(?::\s*(\w+))?[^()]*?\)\s*(<)?-\s*\[\s*\w*\s*(?::\s*([\w|]+))?[^\]]*\]\s*-(>)?\s*"
    r"(?=\(\s*(\w*)\s*(?::\s*(\w+))?)")
# EXPLAIN notifications worth repairing: unknown label / relationship type / property, cross product
REPAIR_STATUSES = ("01N50", "01N51", "01N52", "03N90")


def _strip(q: str) -> str:
    return _STR.sub("''", q)


def _strip_maps(body: str) -> str:
    prev = None
    while prev != body:
        prev, body = body, re.sub(r"\{[^{}]*\}", " ", body)
    return body


def _clauses(q: str) -> list[tuple[str, str]]:
    parts = _CLAUSES.split(_strip_maps(_strip(q)))
    return [(re.sub(r"\s+", " ", k.upper()), t) for k, t in zip(parts[1::2], parts[2::2])]


def _split_items(text: str) -> list[str]:
    items, depth, cur = [], 0, ""
    for ch in text:
        depth += ch in "([{"
        depth -= ch in ")]}"
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        items.append(cur.strip())
    return items


def bindings(q: str, ctx: GraphContext) -> tuple[dict[str, str], dict[str, str]]:
    """Variable -> label and variable -> relationship type, from the patterns in the query."""
    body = _strip(q)
    var_label: dict[str, str] = {}
    var_rel: dict[str, str] = {}
    for m in re.finditer(r"\(\s*([A-Za-z_]\w*)?\s*((?::\s*`?\w+`?\s*)+)", body):
        labs = [x.strip(" `") for x in m.group(2).split(":") if x.strip(" `")]
        if m.group(1) and labs and labs[0] in ctx.node_props:
            var_label[m.group(1)] = labs[0]
    for m in re.finditer(r"\[\s*([A-Za-z_]\w*)?\s*:\s*([\w|:`]+)", body):
        types = [t.strip(" `:") for t in m.group(2).split("|") if t.strip(" `:")]
        if m.group(1) and len(types) == 1 and types[0] in ctx.rel_props:
            var_rel[m.group(1)] = types[0]
    return var_label, var_rel


def schema_issues(q: str, ctx: GraphContext) -> list[str]:
    """Unknown labels / types / properties and relationships used in a direction the graph doesn't have."""
    issues: list[str] = []
    body = _strip(q)
    for m in re.finditer(r"\(\s*([A-Za-z_]\w*)?\s*((?::\s*`?\w+`?\s*)+)", body):
        for lab in [x.strip(" `") for x in m.group(2).split(":") if x.strip(" `")]:
            if lab not in ctx.node_props:
                issues.append(f"Unknown node label :{lab}. Valid labels: {sorted(ctx.node_props)}")
    for m in re.finditer(r"\[\s*([A-Za-z_]\w*)?\s*:\s*([\w|:`]+)", body):
        for t in [t.strip(" `:") for t in m.group(2).split("|") if t.strip(" `:")]:
            if t not in ctx.rel_props:
                issues.append(f"Unknown relationship type :{t}. Valid types: {sorted(ctx.rel_props)}")
    var_label, var_rel = bindings(q, ctx)
    for m in _REL_PATTERN.finditer(body):
        lv, ll, back, rt, fwd, rv, rl = m.groups()
        ll = ll or var_label.get(lv or "")
        rl = rl or var_label.get(rv or "")
        if not (ll and rl and rt and rt in ctx.rel_pairs) or (back and fwd) or not (back or fwd):
            continue
        subj, obj = (ll, rl) if fwd else (rl, ll)
        pairs = ctx.rel_pairs[rt]
        if (subj, obj) in pairs:
            continue
        if (obj, subj) in pairs:
            issues.append(f"Direction reversed: :{rt} goes (:{obj})-[:{rt}]->(:{subj}), not (:{subj})-[:{rt}]->(:{obj}).")
        else:
            ok = ", ".join(f"(:{a})-[:{rt}]->(:{b})" for a, b in sorted(pairs))
            issues.append(f"Relationship :{rt} does not connect :{subj} to :{obj}. It connects {ok}.")
    for m in re.finditer(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)\b", body):
        v, p = m.groups()
        if v in var_label:
            allowed = set(ctx.node_props[var_label[v]])
            if p not in allowed:
                issues.append(f"Property {p} does not exist on :{var_label[v]}. Valid: {sorted(allowed)}")
        elif v in var_rel:
            allowed = set(ctx.rel_props[var_rel[v]])
            if p not in allowed:
                issues.append(f"Property {p} does not exist on :{var_rel[v]}. Valid: {sorted(allowed) or 'none'}")
    return issues


def value_issues(q: str, ctx: GraphContext) -> list[str]:
    """Entity names and categorical values that don't occur in the graph, with the closest real ones."""
    from rapidfuzz import process

    issues: list[str] = []
    var_label, var_rel = bindings(q, ctx)
    lits = [(m.group(2), m.group(3)) for m in re.finditer(
        r"\(\s*(\w*)\s*:\s*(\w+)\s*\{[^}]*?\bname\s*:\s*'((?:[^'\\]|\\.)*)'", q)]
    lits += [(m.group(2), m.group(3)) for m in re.finditer(
        r"\(\s*(\w*)\s*:\s*(\w+)\s*\{[^}]*?\bname\s*:\s*\"((?:[^\"\\]|\\.)*)\"", q)]
    for m in re.finditer(r"\b([A-Za-z_]\w*)\.name\s*=\s*(?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\")", q):
        if m.group(1) in var_label:
            lits.append((var_label[m.group(1)], m.group(2) if m.group(2) is not None else m.group(3)))
    for lab, val in lits:
        val = val.replace("\\'", "'").replace('\\"', '"')
        if lab in ctx.name_sets and val not in ctx.name_sets[lab]:
            close = [c for c, _s, _i in process.extract(val, ctx.names_by_label[lab], limit=3)]
            issues.append(f"No :{lab} node is named {val!r}. Closest existing names: {close}")
    for m in re.finditer(r"\b([A-Za-z_]\w*)\.(\w+)\s*=\s*'((?:[^'\\]|\\.)*)'", q):
        v, p, val = m.groups()
        owner = var_label.get(v) or var_rel.get(v)
        if owner and (owner, p) in ctx.enums and val not in ctx.enums[(owner, p)]:
            issues.append(f"Value {val!r} never occurs in {owner}.{p}. Existing values: {ctx.enums[(owner, p)]}")
    return issues


def cross_match_issues(q: str) -> list[str]:
    """A MATCH clause sharing no variable with what is in scope: a cross product Relate does not warn about."""
    if re.search(r"\bUNION\b|\bCALL\s*\{", q, re.I):
        return []
    bound: set[str] = set()
    issues = []
    n_match = 0
    for k, text in _clauses(q):
        if k in ("MATCH", "OPTIONAL MATCH"):
            n_match += 1
            vs = (set(re.findall(r"\(\s*([A-Za-z_]\w*)", text)) | set(re.findall(r"\[\s*([A-Za-z_]\w*)", text))
                  | set(re.findall(r"\b([A-Za-z_]\w*)\s*=\s*\(", text)))
            if n_match > 1 and not (vs & bound):
                issues.append(f"{k} clause #{n_match} shares no variable with the earlier part of the query, so it pairs "
                              f"every earlier row with every row it finds (a cross product). Reuse an earlier variable "
                              f"to connect the patterns.")
            bound |= vs
        elif k == "WITH":
            t = re.sub(r"^\s*DISTINCT\b", "", text, flags=re.I).strip()
            if t.startswith("*"):
                continue
            new = set(re.findall(r"\bAS\s+([A-Za-z_]\w*)", t, re.I))
            new |= {i for i in (x.strip() for x in t.split(",")) if re.fullmatch(r"[A-Za-z_]\w*", i)}
            bound = new
        elif k == "UNWIND":
            m = re.search(r"\bAS\s+([A-Za-z_]\w*)", text, re.I)
            if m:
                bound.add(m.group(1))
    return issues


def name_grouping_risks(q: str, ctx: GraphContext) -> list[tuple[str, str]]:
    """(label, message) for each place the query groups or de-duplicates by `x.name` on a label whose names are
    not unique. Only a risk: it matters only if the result contains a shared name (see `name_grouping_issues`)."""
    if not ctx.dup_names:
        return []
    var_label, _ = bindings(q, ctx)
    risks = []
    for k, text in _clauses(q):
        if k not in ("WITH", "RETURN"):
            continue
        distinct = bool(re.match(r"\s*DISTINCT\b", text, re.I))
        items = _split_items(re.sub(r"^\s*DISTINCT\b", "", text, flags=re.I))
        has_agg = any(_AGG.search(i) for i in items)
        if not (has_agg or distinct):
            continue
        keys = [i for i in items if not _AGG.search(i)]
        bare = {re.split(r"\s+AS\s+", i, flags=re.I)[0].strip() for i in keys}
        for i in keys:
            m = re.fullmatch(r"([A-Za-z_]\w*)\.name(?:\s+AS\s+\w+)?", i.strip(), re.I)
            if not m:
                continue
            v = m.group(1)
            lab = var_label.get(v)
            if lab in ctx.dup_names and v not in bare:
                what = "groups by" if has_agg else "de-duplicates by"
                risks.append((lab, f"{k} {what} {v}.name, but some :{lab} names belong to several different nodes, "
                                   f"so those nodes get merged into one row. Group/de-duplicate by the node instead "
                                   f"(e.g. WITH {v}, ... or WITH DISTINCT {v}) and return {v}.name afterwards."))
    return risks


def name_grouping_issues(q: str, rows: list[list], ctx: GraphContext) -> list[str]:
    """Post-execution: report a name-grouping risk only when the result really contains a shared name."""
    issues = []
    for lab, msg in name_grouping_risks(q, ctx):
        shared = ctx.dup_name_sets.get(lab, set())
        hits = sorted({c for r in rows for c in r if isinstance(c, str) and c in shared})
        if hits:
            issues.append(f"{msg} The result contains {len(hits)} such shared name(s), e.g. {hits[:3]}.")
    return list(dict.fromkeys(issues))


def anchored_cross_product(q: str) -> bool:
    """True if every comma-separated MATCH pattern pins each part to a named entity, e.g.
    MATCH (a:Player {name: 'X'}), (b:Player {name: 'Y'}): a deliberate cross product of single nodes (comparisons)."""
    masked = _STR.sub(lambda m: m.group(0)[0] + "_" * (len(m.group(0)) - 2) + m.group(0)[-1], q)
    found = False
    for m in re.finditer(r"\bMATCH\b(.*?)(?=\b(?:OPTIONAL\s+MATCH|MATCH|WITH|UNWIND|RETURN|WHERE|ORDER\s+BY|CALL|UNION)\b|$)",
                         masked, re.I | re.S):
        parts = _split_items(m.group(1))
        if len(parts) < 2:
            continue
        found = True
        if not all(re.search(r"\{[^}]*\bname\s*:", part) for part in parts):
            return False
    return found


def explain_issues(explain_result: dict, cypher: str = "") -> list[str]:
    if not explain_result.get("ok"):
        return [f"EXPLAIN failed: {explain_result.get('error')}"]
    skip_cross = bool(cypher) and anchored_cross_product(cypher)
    return [f"Database warning {n.get('gql_status')}: {n.get('description')}"
            for n in explain_result.get("notifications", []) if (n.get("gql_status") or "") in REPAIR_STATUSES
            and not (skip_cross and n.get("gql_status") == "03N90") and not _temporal_accessor(n)]


TEMPORAL_FIELDS = {"year", "quarter", "month", "week", "weekyear", "day", "ordinaldate", "dayofweek", "dayofquarter",
                   "hour", "minute", "second", "millisecond", "microsecond", "nanosecond", "timezone", "offset",
                   "epochseconds", "epochmillis"}


def _temporal_accessor(n: dict) -> bool:
    """Relate's EXPLAIN reports `d.year` on a date value as an unknown property key (01N52); it is a valid accessor."""
    m = re.search(r"property key `(\w+)`", n.get("description") or "")
    return n.get("gql_status") == "01N52" and bool(m) and m.group(1).lower() in TEMPORAL_FIELDS


def static_issues(q: str, ctx: GraphContext) -> list[str]:
    issues = schema_issues(q, ctx) + value_issues(q, ctx) + cross_match_issues(q)
    return list(dict.fromkeys(issues))


def _mask_literals(q: str) -> str:
    return _STR.sub(lambda m: m.group(0)[0] + "_" * (len(m.group(0)) - 2) + m.group(0)[-1], q)


def flipped_variants(q: str, ctx: GraphContext, limit: int = 4) -> list[tuple[str, str, str]]:
    """For each directed same-label relationship in the query (e.g. (:Character)-[:killedBy]->(:Character)),
    the query with only that arrow reversed. Returns [(rel type, label, flipped query)]."""
    masked = _mask_literals(q)
    var_label, _ = bindings(q, ctx)
    out = []
    for m in _REL_PATTERN.finditer(masked):
        lv, ll, back, rt, fwd, rv, rl = m.groups()
        ll = ll or var_label.get(lv or "")
        rl = rl or var_label.get(rv or "")
        if not rt or "|" in rt or bool(back) == bool(fwd) or not ll or ll != rl or rt not in ctx.rel_pairs:
            continue
        if (ll, ll) not in ctx.rel_pairs[rt]:
            continue
        seg = masked[m.start():m.end()]
        a = re.search(r"(<)?-\s*\[[^\]]*\]\s*-(>)?\s*$", seg)
        if not a:
            continue
        s0, e0 = m.start() + a.start(), m.start() + a.end()
        arrow = q[s0:e0]
        inner = re.search(r"\[[^\]]*\]", arrow).group(0)
        new = f"-{inner}->" if back else f"<-{inner}-"
        out.append((rt, ll, q[:s0] + new + " " + q[e0:]))
        if len(out) >= limit:
            break
    return out


def direction_issues(q: str, rows: list[list], ctx: GraphContext, run) -> list[str]:
    """Post-execution, empty results only: if reversing one same-label relationship makes the query return rows,
    the direction is probably wrong. `run(cypher) -> {"ok", "rows"}` executes a query."""
    if rows:
        return []
    issues = []
    for rt, lab, q2 in flipped_variants(q, ctx):
        r = run(q2)
        if r.get("ok") and r.get("rows"):
            ex = next((f" For example, ({a})-[:{rt}]->({b}) means: {a} {rt} {b}." for sl, a, ol, b in
                       ctx.edge_examples.get(rt, []) if sl == ol == lab), "")
            issues.append(f"The query returns no rows, but with :{rt} reversed it returns {len(r['rows'])}. "
                          f"(:{lab})-[:{rt}]->(:{lab}) reads 'subject {rt} object'; check which side is which.{ex}")
    return issues
