"""Link question mentions to exact entity names and categorical values in the graph."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .context import GraphContext, norm

STOP = {"the", "a", "an", "of", "in", "on", "and", "or", "for", "to", "is", "are", "was", "what", "which", "who",
        "how", "many", "with", "by", "at", "from", "that", "have", "has", "their", "its", "as", "be", "list", "name",
        "names", "number", "count", "all", "any", "most", "least", "more", "less", "than", "each", "per"}
CONNECTORS = {"of", "the", "and", "de", "la", "di", "van", "von", "in", "on", "at", "for", "to"}
MAX_SPAN = 10
SMALL_LABEL = 50  # lowercase one-word mentions are only trusted for small label sets (e.g. positions)
FUZZY_CUTOFF = 88.0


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


def _fuzzy_link(question: str, toks: list[re.Match[str]], used: set[int], ctx: GraphContext,
                entities: list[tuple[str, str]]) -> None:
    """Fallback for slightly misspelled proper nouns or omitted suffixes (e.g. 'Future Diary' -> '... universe')."""
    from rapidfuzz import fuzz, process

    label_words = {norm(lab) for lab in ctx.node_props} | {norm(lab) + "s" for lab in ctx.node_props}
    skip_single = STOP | {w + "s" for w in STOP} | label_words
    norm_names = getattr(ctx, "norm_names", None) or sorted(ctx.name_index)
    if not norm_names:
        return
    i = 0
    while i < len(toks):
        t0 = toks[i].group()
        if i in used or not (t0[0].isupper() or any(c.isdigit() for c in t0)):
            i += 1
            continue
        if i == 0 and norm(t0) in STOP:
            i += 1
            continue
        j = i + 1
        while j < len(toks) and j not in used and j - i < 6:
            tj = toks[j].group()
            if tj[0].isupper() or any(c.isdigit() for c in tj):
                j += 1
            elif (norm(tj) in CONNECTORS and j + 1 < len(toks) and (j + 1) not in used
                  and (toks[j + 1].group()[0].isupper() or any(c.isdigit() for c in toks[j + 1].group()))):
                j += 1
            else:
                break
        matched = False
        for end in range(j, i, -1):
            key = norm(question[toks[i].start(): toks[end - 1].end()])
            if not key or key in STOP:
                continue
            if f"{key} universe" in ctx.name_index and (end - i >= 2 or (i > 0 and key not in skip_single)):
                for h in sorted(ctx.name_index[f"{key} universe"])[:4]:
                    if h not in entities:
                        entities.append(h)
                used.update(range(i, end))
                i = end
                matched = True
                break
            multi = " " in key
            if multi and len(key) >= 5:
                pass
            elif not multi and i > 0 and len(key) >= 6 and key not in skip_single and j - i == 1 and not _has_unmatched_proper_neighbor(i, toks, ctx):
                pass
            else:
                continue
            hit = process.extractOne(key, norm_names, scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF)
            if hit:
                for h in sorted(ctx.name_index[hit[0]])[:4]:
                    if h not in entities:
                        entities.append(h)
                used.update(range(i, end))
                i = end
                matched = True
                break
        if not matched:
            i += 1


def _has_unmatched_proper_neighbor(idx: int, toks: list[re.Match[str]], ctx: GraphContext) -> bool:
    """True when an adjacent non-initial token is an unmatched capitalized proper noun (e.g. 'Edgar Rice Burroughs')."""
    for nb in (idx - 1, idx + 1):
        if 0 < nb < len(toks):
            nt = toks[nb].group()
            nk = norm(nt)
            if nt[0].isupper() and nk not in STOP and nk not in ctx.name_index:
                return True
    return False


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
                if not small and _has_unmatched_proper_neighbor(i, toks, ctx):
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
    _fuzzy_link(question, toks, used, ctx, entities)

    qn = f" {norm(question)} "
    categorical = []
    for (owner, p), vals in ctx.enums.items():
        hit = [v for v in vals if len(norm(v)) >= 3 and f" {norm(v)} " in qn]
        categorical.append((owner, p, vals, hit))
    return Links(entities[:max_entities], categorical)
