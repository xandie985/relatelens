"""Link question mentions to exact entity names and categorical values in the graph."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .context import GraphContext, norm

STOP = {"the", "a", "an", "of", "in", "on", "and", "or", "for", "to", "is", "are", "was", "what", "which", "who",
        "how", "many", "with", "by", "at", "from", "that", "have", "has", "their", "its", "as", "be", "list", "name",
        "names", "number", "count", "all", "any", "most", "least", "more", "less", "than", "each", "per"}
MAX_SPAN = 10
SMALL_LABEL = 50  # lowercase one-word mentions are only trusted for small label sets (e.g. positions)


@dataclass
class Links:
    entities: list[tuple[str, str]]          # (exact name, label)
    categorical: list[tuple[str, str, list[str], list[str]]]  # (owner, prop, all values, values mentioned)

    def prompt_text(self) -> str:
        out = []
        if self.entities:
            out.append("Entities from the question that exist in the graph (use these exact names):")
            out += [f"- {nm!r} (:{lab})" for nm, lab in self.entities]
        if self.categorical:
            out.append("All values of categorical properties:")
            for owner, p, vals, hit in self.categorical:
                out.append(f"- {owner}.{p} ∈ {vals}" + (f"  (question mentions: {hit})" if hit else ""))
        return "\n".join(out)


def link(question: str, ctx: GraphContext, max_entities: int = 15) -> Links:
    toks = list(re.finditer(r"[\w'’.\-&]+", question))
    found: list[tuple[int, int, list[tuple[str, str]]]] = []
    for i in range(len(toks)):
        for j in range(min(len(toks), i + MAX_SPAN), i, -1):
            key = norm(question[toks[i].start(): toks[j - 1].end()])
            if not key or key not in ctx.name_index:
                continue
            if j - i == 1:
                t = toks[i].group()
                small = any(len(ctx.names_by_label[lab]) <= SMALL_LABEL for _n, lab in ctx.name_index[key])
                if key in STOP or len(key) < 3 or not (t[0].isupper() or any(c.isdigit() for c in t) or small):
                    continue
            found.append((i, j, sorted(ctx.name_index[key])))
            break
    found.sort(key=lambda x: (-(x[1] - x[0]), x[0]))  # longest mention wins
    used: set[int] = set()
    entities: list[tuple[str, str]] = []
    for i, j, hits in found:
        if used & set(range(i, j)):
            continue
        used |= set(range(i, j))
        entities.extend(h for h in hits[:4] if h not in entities)

    qn = f" {norm(question)} "
    categorical = []
    for (owner, p), vals in ctx.enums.items():
        hit = [v for v in vals if len(norm(v)) >= 3 and f" {norm(v)} " in qn]
        categorical.append((owner, p, vals, hit))
    return Links(entities[:max_entities], categorical)
