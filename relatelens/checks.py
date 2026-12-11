"""Pre-execution checks for generated Cypher.

Each check returns human-readable issues that are fed back to the model for repair. All checks are
static (no execution) except `explain_issues`, which reads Relate's EXPLAIN errors and notifications.
Validated to raise no issue on any of the 844 CypherBench test gold queries.
"""
from __future__ import annotations

import json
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


def _raw_clauses(q: str) -> list[tuple[str, str]]:
    """Clause split preserving original property maps and string literals."""
    masked = _mask_literals(q)
    ms = list(_CLAUSES.finditer(masked))
    out: list[tuple[str, str]] = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(q)
        out.append((re.sub(r"\s+", " ", m.group(1).upper()), q[m.end():end]))
    return out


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
    issues.extend(return_issues(q, ctx))
    return issues


def return_issues(q: str, ctx: GraphContext) -> list[str]:
    """Flag bare node variables returned directly in the final RETURN when the label has a `name` property."""
    masked = _mask_literals(q)
    starts = [x.end() for x in re.finditer(r"\bRETURN\b", masked, re.I)]
    if not starts:
        return []
    start = starts[-1]
    tail = re.search(r"\b(ORDER\s+BY|SKIP|LIMIT|UNION)\b", masked[start:], re.I)
    end = start + tail.start() if tail else len(q)
    seg = re.sub(r"^\s*DISTINCT\b", "", masked[start:end], flags=re.I)
    var_label, _ = bindings(q, ctx)
    # Remove any variable name shadowed by a non-identity `WITH <expr> AS v` alias
    for k, text in _clauses(q[:start]):
        if k == "WITH":
            for m in re.finditer(r"([^,]+?)\s+AS\s+([A-Za-z_]\w*)\b", text, re.I):
                if m.group(1).strip() != m.group(2):
                    var_label.pop(m.group(2), None)
    issues = []
    for item in _split_items(seg):
        m = re.fullmatch(r"([A-Za-z_]\w*)(?:\s+AS\s+\w+)?", item.strip(), re.I)
        if m:
            v = m.group(1)
            lab = var_label.get(v)
            if lab and "name" in ctx.node_props.get(lab, {}):
                issues.append(
                    f"RETURN returns the whole node {v} (:{lab}); return a property such as {v}.name instead."
                )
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


def _is_anchored_text(text: str) -> bool:
    return bool(re.search(r"\{[^}]*\bname\s*:|\b[A-Za-z_]\w*\.name\s*=", text))


_EXPR_WORDS = {"CASE", "WHEN", "THEN", "ELSE", "END", "AND", "OR", "XOR", "NOT", "NULL", "TRUE", "FALSE", "IS", "IN"}


def _drop_agg_calls(expr: str) -> str:
    """Remove each aggregate call, arguments included: `max(n.x) + 1` -> ` + 1`."""
    out, i = "", 0
    for m in _AGG.finditer(expr):
        if m.start() < i:  # nested inside a call already removed
            continue
        depth, j = 1, m.end()
        while j < len(expr) and depth:
            depth += {"(": 1, ")": -1}.get(expr[j], 0)
            j += 1
        out += expr[i:m.start()]
        i = j
    return out + expr[i:]


def _aggregate_only(items_text: str) -> bool:
    """True if every projected item uses aggregates and no grouping key, e.g. `WITH max(c) AS top, count(*) AS n`.
    Such a WITH leaves exactly one row, so a following unconnected MATCH multiplies nothing."""
    items = _split_items(items_text)
    if not items:
        return False
    for item in items:
        expr = re.sub(r"\s+AS\s+[A-Za-z_]\w*\s*$", "", item, flags=re.I)
        if not _AGG.search(expr):
            return False
        rest = _STR.sub(" ", _drop_agg_calls(expr))
        names = re.findall(r"\b([A-Za-z_]\w*)\b(?!\s*\()", rest)  # identifiers that are not function names
        if any(n.upper() not in _EXPR_WORDS for n in names):
            return False
    return True


def cross_match_issues(q: str) -> list[str]:
    """A MATCH clause sharing no variable with what is in scope: a cross product Relate does not warn about.
    Not raised when the rows in scope have collapsed to one (aggregate-only WITH, or LIMIT 1), as in
    `WITH max(n) AS top MATCH (p:Player) ...`: pairing every row with a single row is harmless."""
    if re.search(r"\bUNION\b|\bCALL\s*\{", q, re.I):
        return []
    bound: set[str] = set()
    issues = []
    n_match = 0
    raw = _raw_clauses(q)
    anchored_so_far = True
    single_row = False
    for idx, (k, orig_text) in enumerate(raw):
        raw_text = _mask_literals(orig_text)
        text = _strip_maps(raw_text)
        if k in ("MATCH", "OPTIONAL MATCH"):
            n_match += 1
            where_txt = _mask_literals(raw[idx + 1][1]) if idx + 1 < len(raw) and raw[idx + 1][0] == "WHERE" else ""
            this_anchored = _is_anchored_text(raw_text + " " + where_txt)
            vs = (set(re.findall(r"\(\s*([A-Za-z_]\w*)", text)) | set(re.findall(r"\[\s*([A-Za-z_]\w*)", text))
                  | set(re.findall(r"\b([A-Za-z_]\w*)\s*=\s*\(", text)))
            if n_match > 1 and not (vs & bound) and not single_row and not (anchored_so_far and this_anchored):
                issues.append(f"{k} clause #{n_match} shares no variable with the earlier part of the query, so it pairs "
                              f"every earlier row with every row it finds (a cross product). Reuse an earlier variable "
                              f"to connect the patterns.")
            anchored_so_far = anchored_so_far and this_anchored
            bound |= vs
            single_row = False
        elif k == "WITH":
            t = re.sub(r"^\s*DISTINCT\b", "", text, flags=re.I).strip()
            if t.startswith("*"):
                continue
            new = set(re.findall(r"\bAS\s+([A-Za-z_]\w*)", t, re.I))
            new |= {i for i in (x.strip() for x in t.split(",")) if re.fullmatch(r"[A-Za-z_]\w*", i)}
            bound = new
            single_row = _aggregate_only(t)
        elif k == "LIMIT":
            if re.fullmatch(r"\s*1\s*", text):
                single_row = True
        elif k == "UNWIND":
            m = re.search(r"\bAS\s+([A-Za-z_]\w*)", text, re.I)
            if m:
                bound.add(m.group(1))
            single_row = False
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
    map_keys = map_literal_keys(cypher) if cypher else set()
    return [f"Database warning {n.get('gql_status')}: {n.get('description')}"
            for n in explain_result.get("notifications", []) if (n.get("gql_status") or "") in REPAIR_STATUSES
            and not (skip_cross and n.get("gql_status") == "03N90") and not _temporal_accessor(n)
            and not _map_key_access(n, map_keys)]


# `(p:Player {` or `-[r:playsFor {`: a property map in a pattern. `collect({` is a call, `[{` a list literal.
_PATTERN_MAP_PREFIX = re.compile(r"(?:(?<!\w)\(|-\s*\[)\s*`?\w*`?\s*(?::\s*[`\w|&!%]+\s*)*$")
_SUBQUERY_PREFIX = re.compile(r"\b(?:COUNT|EXISTS|COLLECT|CALL)\s*$", re.I)


def map_literal_keys(q: str) -> set[str]:
    """Keys defined in map literals and map projections, e.g. `collect({player: p, n: c})` or `p {.name, total: c}`.
    Property maps inside node or relationship patterns, `(p:Player {name: 'X'})`, are not counted: their keys must
    exist in the graph."""
    masked = _mask_literals(q)
    keys: set[str] = set()
    stack: list[tuple[int, bool]] = []  # (start of map body, is a literal map)
    for i, ch in enumerate(masked):
        if ch == "{":
            before = masked[:i]
            stack.append((i + 1, not (_PATTERN_MAP_PREFIX.search(before) or _SUBQUERY_PREFIX.search(before))))
        elif ch == "}" and stack:
            start, literal = stack.pop()
            if literal:
                body = _strip_maps(masked[start:i])  # nested maps are handled on their own
                keys |= set(re.findall(r"(?:^|,)\s*`?([A-Za-z_]\w*)`?\s*:", body))
    return keys


def _map_key_access(n: dict, map_keys: set[str]) -> bool:
    """Relate's EXPLAIN reports `e.player` on a map value as an unknown property key (01N52) when `player` is a key
    of a map the query builds itself; the query is valid and runs."""
    m = re.search(r"property key `(\w+)`", n.get("description") or "")
    return n.get("gql_status") == "01N52" and bool(m) and m.group(1) in map_keys


TEMPORAL_FIELDS = {"year", "quarter", "month", "week", "weekyear", "day", "ordinaldate", "dayofweek", "dayofquarter",
                   "hour", "minute", "second", "millisecond", "microsecond", "nanosecond", "timezone", "offset",
                   "epochseconds", "epochmillis"}


def _temporal_accessor(n: dict) -> bool:
    """Relate's EXPLAIN reports `d.year` on a date value as an unknown property key (01N52); it is a valid accessor."""
    m = re.search(r"property key `(\w+)`", n.get("description") or "")
    return n.get("gql_status") == "01N52" and bool(m) and m.group(1).lower() in TEMPORAL_FIELDS


def _var_tokens(name: str) -> set[str]:
    return set(re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))


def role_direction_issues(q: str, ctx: GraphContext) -> list[str]:
    """Static check for role-arrow contradictions on directed same-label edges, e.g. `(killer)-[:killedBy]->(victim)`."""
    body = _strip(q)
    var_label, _ = bindings(q, ctx)
    issues: list[str] = []
    for m in _REL_PATTERN.finditer(body):
        lv, ll, back, rt, fwd, rv, rl = m.groups()
        if not lv or not rv or not rt or "|" in rt or bool(back) == bool(fwd):
            continue
        ll = ll or var_label.get(lv)
        rl = rl or var_label.get(rv)
        if not ll or ll != rl or (ll, ll) not in ctx.rel_pairs.get(rt, set()):
            continue
        subj_var, obj_var = (lv, rv) if fwd else (rv, lv)
        stoks, otoks = _var_tokens(subj_var), _var_tokens(obj_var)
        bad = False
        m_has = re.fullmatch(r"has([A-Z]\w*)", rt)
        if m_has:
            role = m_has.group(1).lower()
            bad = (
                (role in stoks and role not in otoks)
                or (role in ("father", "mother", "parent") and bool(otoks & {"child", "children", "son", "daughter", "kid"}))
                or (role == "student" and bool(otoks & {"teacher", "teachers", "master", "mentor"}))
            )
        elif re.fullmatch(r"\w+?By", rt):
            bad = bool(stoks & {"killer", "killers", "murderer", "assassin"}) or bool(otoks & {"victim", "victims"})
        if bad:
            ex = next((f" For example, ({a})-[:{rt}]->({b}) means: {a} {rt} {b}."
                       for sl, a, ol, b in ctx.edge_examples.get(rt, []) if sl == ol == ll), "")
            issues.append(
                f"Role/direction contradiction on :{rt}: ({subj_var})-[:{rt}]->({obj_var}) puts the wrong role on "
                f"the arrow; (:{ll})-[:{rt}]->(:{ll}) reads 'subject {rt} object'.{ex}"
            )
    return issues


def pinned_count_issues(q: str, ctx: GraphContext) -> list[str]:
    """Flag count([DISTINCT] v) when `v` is pinned to a single exact `name` literal (always yields 1)."""
    masked = _mask_literals(q)
    if re.search(r"\bUNION\b|\bCALL\s*\{", masked, re.I):
        return []
    var_label, _ = bindings(q, ctx)
    pinned: set[str] = set()
    for m in re.finditer(r"\(\s*([A-Za-z_]\w*)\s*(?::\s*\w+)?\s*\{[^}]*\bname\s*:", masked):
        pinned.add(m.group(1))
    for k, txt in _raw_clauses(q):
        if k == "WHERE":
            tm = _mask_literals(txt)
            if re.search(r"\bOR\b", tm, re.I):
                continue
            for m in re.finditer(r"\b([A-Za-z_]\w*)\.name\s*=", tm):
                pinned.add(m.group(1))
    issues: list[str] = []
    flagged: set[str] = set()
    for k, txt in _raw_clauses(q):
        if k not in ("WITH", "RETURN"):
            continue
        items = _split_items(re.sub(r"^\s*DISTINCT\b", "", _mask_literals(txt), flags=re.I))
        for v in sorted(pinned - flagged):
            lab = var_label.get(v)
            hit = next((m for it in items
                        for m in [re.search(rf"\bcount\s*\(\s*(DISTINCT\s+)?{re.escape(v)}\s*\)", it, re.I)] if m), None)
            if not lab or not hit:
                continue
            # count(v) without DISTINCT counts rows (paths), which is meaningful unless the rows are grouped per
            # another node: then each group holds that node's edges to the one pinned v, i.e. 1.
            grouped_by_other = any(
                not _AGG.search(it)
                and set(re.findall(r"\b([A-Za-z_]\w*)\b", re.split(r"\s+AS\s+", it, flags=re.I)[0])) & (set(var_label) - {v})
                for it in items
            )
            if hit.group(1) or grouped_by_other:
                flagged.add(v)
                issues.append(
                    f"Variable {v} is filtered to a single name and then counted with count(... {v}), which is always 1. "
                    f"Keep the filter on one variable and count related :{lab} nodes with a separate OPTIONAL MATCH variable."
                )
    return issues


_EXPR_KEYWORDS = {"AS", "AND", "OR", "NOT", "XOR", "NULL", "TRUE", "FALSE", "IS", "IN", "CASE", "WHEN", "THEN",
                  "ELSE", "END", "STARTS", "ENDS", "WITH", "CONTAINS", "DISTINCT"}


def _row_key(r: list) -> str:
    return json.dumps(r, sort_keys=True, default=str)


def dedupe_rewrite(q: str, rows: list[list], ctx: GraphContext) -> str | None:
    """Result-aware: when the result repeats rows and the final RETURN only projects properties of matched nodes
    (no DISTINCT, no aggregate), return the query with `WITH DISTINCT <those nodes>` before RETURN. That keeps
    one row per node combination (the same nodes reached by several paths, e.g. two stints at one team), while
    different nodes that only share a name stay separate. None when the rewrite does not apply."""
    if len(rows) < 2 or len({_row_key(r) for r in rows}) == len(rows):
        return None
    m = _mask_literals(q)
    if re.search(r"\bUNION\b|\bCALL\s*\{", m, re.I):
        return None
    rets = list(re.finditer(r"\bRETURN\b", m, re.I))
    if not rets:
        return None
    kw = rets[-1]
    tail = re.search(r"\b(ORDER\s+BY|SKIP|LIMIT)\b", m[kw.end():], re.I)
    body = m[kw.end(): kw.end() + tail.start()] if tail else m[kw.end():]
    if re.match(r"\s*DISTINCT\b", body, re.I) or _AGG.search(body):
        return None
    var_label, _ = bindings(q, ctx)
    used: set[str] = set()
    for item in _split_items(body):
        expr = re.split(r"\s+AS\s+", item, flags=re.I)[0]
        for tok in re.findall(r"(?<![.\w$])([A-Za-z_]\w*)\b(?!\s*\()", expr):
            if tok.upper() in _EXPR_KEYWORDS or not tok.strip("_"):
                continue
            if tok not in var_label:
                return None
            used.add(tok)
    if not used:
        return None
    return f"{q[:kw.start()]}WITH DISTINCT {', '.join(sorted(used))}\n{q[kw.start():]}"


def is_pure_dedupe(rows: list[list], new_rows: list[list]) -> bool:
    """`new_rows` only drops repeated rows of `rows`: fewer rows, same set of distinct rows."""
    return 0 < len(new_rows) < len(rows) and {_row_key(r) for r in new_rows} == {_row_key(r) for r in rows}


def static_issues(q: str, ctx: GraphContext) -> list[str]:
    issues = (schema_issues(q, ctx) + role_direction_issues(q, ctx) + pinned_count_issues(q, ctx)
              + value_issues(q, ctx) + cross_match_issues(q))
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


def _split_and(where_text: str) -> list[str]:
    """Split a WHERE predicate by top-level AND (ignoring string literals and brackets)."""
    masked = _mask_literals(where_text)
    depth = 0
    cuts = [0]
    i = 0
    n = len(masked)
    while i < n:
        ch = masked[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and masked[i:i + 3].upper() == "AND":
            prev_ok = i == 0 or not (masked[i - 1].isalnum() or masked[i - 1] == "_")
            next_ok = i + 3 == n or not (masked[i + 3].isalnum() or masked[i + 3] == "_")
            if prev_ok and next_ok:
                cuts.append(i)
                cuts.append(i + 3)
                i += 3
                continue
        i += 1
    cuts.append(len(where_text))
    return [where_text[a:b].strip() for a, b in zip(cuts[0::2], cuts[1::2]) if where_text[a:b].strip()]


def _hop_prefixes(seg: str) -> list[str]:
    """Growing 1-hop, 2-hop, ... prefixes of a single path pattern `(a)-[r1]->(b)-[r2]->(c)`."""
    masked = _mask_literals(seg)
    node_ends: list[int] = []
    i = 0
    n = len(masked)
    paren = 0
    bracket = 0
    brace = 0
    while i < n:
        ch = masked[i]
        if ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
            if paren == 0 and bracket == 0 and brace == 0:
                node_ends.append(i + 1)
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket = max(0, bracket - 1)
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)
        i += 1
    if len(node_ends) <= 2:
        return []
    return [seg[:end].strip() for end in node_ends[1:]]


def explain_empty(q: str, ctx: GraphContext, run) -> list[str]:
    """Two-phase zero-row diagnosis via COUNT {} subqueries:
    Phase 1 checks MATCH topology (and growing hop prefixes); Phase 2 checks individual WHERE predicates."""
    masked = _mask_literals(q)
    if re.search(r"\bUNION\b|\bCALL\s*\{", masked, re.I):
        return []
    ret = re.search(r"\bRETURN\b", masked, re.I)
    if not ret:
        return []
    body = q[:ret.start()].strip()
    body_masked = masked[:ret.start()]
    clauses_m = list(_CLAUSES.finditer(body_masked))
    if not clauses_m:
        return []

    last_kw = re.sub(r"\s+", " ", clauses_m[-1].group(1).upper())
    if last_kw == "WHERE":
        match_part = body[:clauses_m[-1].start()].strip()
        where_part = body[clauses_m[-1].end():].strip()
    else:
        match_part = body
        where_part = ""

    def count_of(sub: str) -> int | None:
        r = run(f"RETURN COUNT {{ {sub} }} AS c")
        if r.get("ok") and r.get("rows"):
            return int(r["rows"][0][0])
        return None

    topo_count = count_of(match_part)
    if topo_count is None:
        return []

    if topo_count == 0:
        # Phase 1: bisect MATCH patterns / growing hop prefixes
        raw = _raw_clauses(body)
        segs = [s for k, txt in raw if k == "MATCH" for s in _split_items(txt)]
        if not segs:
            return ["The MATCH pattern returned 0 rows."]
        notes: list[str] = []
        all_positive = True
        for seg in segs:
            c = count_of(f"MATCH {seg}")
            if c is None:
                continue
            if c == 0:
                all_positive = False
                prefixes = _hop_prefixes(seg)
                if prefixes:
                    prev_c = None
                    for hop_idx, pref in enumerate(prefixes, 1):
                        hc = count_of(f"MATCH {pref}")
                        if hc == 0:
                            tail_hint = f" (hop {hop_idx - 1} matched {prev_c})" if prev_c is not None else ""
                            notes.append(f"Empty at hop {hop_idx}: MATCH {pref} matched 0 rows{tail_hint}.")
                            break
                        prev_c = hc
                    else:
                        notes.append(f"Empty pattern: MATCH {seg} matched 0 rows.")
                else:
                    notes.append(f"Empty pattern: MATCH {seg} matched 0 rows.")
        if notes:
            return notes
        if all_positive and len(segs) > 1:
            return ["Each MATCH pattern matches rows individually, but no single node satisfies all patterns together."]
        return ["The MATCH topology returned 0 rows."]

    if not where_part:
        return []

    # Phase 2: topology > 0, bisect WHERE conjuncts
    conjuncts = _split_and(where_part)
    if not conjuncts:
        return []
    counts: list[tuple[str, int]] = []
    for conj in conjuncts:
        c = count_of(f"{match_part} WHERE {conj}")
        if c is not None:
            counts.append((conj, c))
    if not counts:
        return []
    zeros = [conj for conj, c in counts if c == 0]
    if zeros:
        return [f"Empty at filter (out of {topo_count} pattern matches): WHERE {conj} matched 0 rows."
                for conj in zeros]
    if len(counts) >= 2:
        summary = ", ".join(f"{conj} ({c})" for conj, c in counts)
        return [f"Likely empty: pattern matches {topo_count} row(s) and each condition matches individually "
                f"[{summary}], but no result satisfies all conditions together."]
    return []
