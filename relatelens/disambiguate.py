"""Tell apart answer rows whose names are shared by several different nodes.

If an answer contains e.g. "Splinter" four times, those are four different :Character nodes. We re-run the final
query with each such node's describing property (e.g. `description`) added next to its name, and keep the extra
column only if the original columns come back unchanged. Otherwise we fall back to a note.
"""
from __future__ import annotations

import re

from .checks import _split_items
from .context import GraphContext

DESCRIBING_PROPS = ("description", "summary", "title")
_TAIL = re.compile(r"\b(ORDER\s+BY|SKIP|LIMIT)\b", re.I)


def _mask(q: str) -> str:
    """Replace string-literal contents with '_' (same length) so keyword positions are reliable."""
    return re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", lambda m: m.group(0)[0] + "_" * (len(m.group(0)) - 2)
                  + m.group(0)[-1], q)


def describing_prop(ctx: GraphContext, label: str) -> str | None:
    return next((p for p in DESCRIBING_PROPS if p in ctx.node_props.get(label, {})), None)


def augment(q: str, ctx: GraphContext, var_label: dict[str, str]) -> tuple[str, list[tuple[int, str]]] | None:
    """Add `v.<describing prop>` after every `v.name` item of the final RETURN whose label has shared names.
    Returns (new query, [(index of the name column, label)]) or None if nothing can be added."""
    if re.search(r"\bUNION\b", q, re.I):
        return None
    m = _mask(q)
    starts = [x.end() for x in re.finditer(r"\bRETURN\b", m, re.I)]
    if not starts:
        return None
    start = starts[-1]
    tail = _TAIL.search(m, start)
    end = tail.start() if tail else len(q)
    segment = q[start:end]
    distinct = re.match(r"\s*DISTINCT\b", segment, re.I)
    body = segment[distinct.end():] if distinct else segment
    items = _split_items(body)
    if len(items) != len(_split_items(_mask(body))):
        return None
    out, added = [], []
    for i, item in enumerate(items):
        out.append(item)
        mm = re.fullmatch(r"([A-Za-z_]\w*)\.name(?:\s+AS\s+(\w+))?", item.strip(), re.I)
        if not mm:
            continue
        lab = var_label.get(mm.group(1))
        prop = describing_prop(ctx, lab) if lab in ctx.dup_names else None
        if prop:
            out.append(f"{mm.group(1)}.{prop} AS __about_{i}")
            added.append((i, lab))
    if not added:
        return None
    new_return = (" DISTINCT " if distinct else " ") + ", ".join(out) + " "
    return q[:start] + new_return + q[end:], added


def shared_names_in(rows: list[list], ctx: GraphContext) -> dict[str, list[str]]:
    """{label: [shared names that appear in the rows]}"""
    cells = {c for r in rows for c in r if isinstance(c, str)}
    return {lab: sorted(cells & names) for lab, names in ctx.dup_name_sets.items() if cells & names}
