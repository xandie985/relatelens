"""Schema-generated menus: turn any Relate graph into small choices a 1-2B model can make.

Nothing here is written for a particular graph. From the schema (labels, properties, relationship endpoints, example
edges) and the entities linked in the question, it builds two short menus:

1. a *view*: which relationship path, starting from a linked entity, in which direction (each shown with a real edge
   so direction is concrete). Labels without a ``name`` property (e.g. reified link nodes) are walked through, so
   two-hop paths appear as one view;
2. a *form*: what to return over that view (list, count, a property of the link, shared by two entities, a chain,
   everything reachable).

Code writes the Cypher. The model only picks from the menus (best with schema-constrained decoding).

>>> m = Menu(GraphContext.from_db("graph.rl"))
>>> views = m.views(link(question, m.ctx).entities)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .context import GraphContext

SKIP_PROPS = {"name", "eid", "key", "aliases", "description", "source_page", "note_refs"}


@dataclass
class View:
    label: str                 # what the question asks about (the far end)
    pattern: str               # Cypher path from anchor `a` to target `t`; `r` = the first relationship
    anchor_label: str | None   # label of the linked entity the path starts from (None: graph-wide)
    rel: str                   # first relationship type (for link properties)
    self_rel: str | None       # set when the relationship joins a label to itself (chains)
    text: str                  # what the model sees
    example: str = ""
    direction: str = "out"
    preview: str = ""          # what this view returns for the linked entity (filled by Menu.ground)
    n: int = -1

    def key(self) -> str:
        return self.text


@dataclass
class Choice:
    view: View
    form: str
    cypher: str
    params: dict = field(default_factory=dict)


class Menu:
    def __init__(self, ctx: GraphContext) -> None:
        self.ctx = ctx
        self.named = {lab for lab, props in ctx.node_props.items() if "name" in props}
        self.edges: list[tuple[str, str, str]] = sorted(
            (a, r, b) for r, pairs in ctx.rel_pairs.items() for a, b in pairs)

    # ------------------------------------------------------------------ helpers
    def disp(self, label: str) -> str:
        props = self.ctx.node_props.get(label, {})
        if "name" in props:
            return "name"
        for p in ("text", "title", "label"):
            if p in props:
                return p
        return next((p for p, t in props.items() if t == "str"), "name")

    def example(self, rel: str, a: str, b: str) -> str:
        for sl, x, ol, y in self.ctx.edge_examples.get(rel, []):
            if sl == a and ol == b:
                return f"'{x}' {rel} '{y}'"
        return ""

    # ------------------------------------------------------------------ step 1: views
    def views(self, entities: list[tuple[str, str]]) -> list[View]:
        """Views starting from the first linked entity of each label; graph-wide views if nothing was linked."""
        out: list[View] = []
        seen_labels: list[str] = []
        for _name, lab in entities:
            if lab not in seen_labels:
                seen_labels.append(lab)
        if not seen_labels:
            for a, r, b in self.edges:
                out.append(View(a, f"(t:{a})-[r:{r}]->(:{b})", None, r, r if a == b else None,
                                f"{a} -{r}-> {b}, over the whole graph", self.example(r, a, b)))
            return out
        for lab in seen_labels:
            nm = next(n for n, l in entities if l == lab)
            for a, r, b in self.edges:
                if a == lab:  # outgoing
                    out.append(View(b, f"(a:{a} {{name:$a}})-[r:{r}]->(t:{b})", lab, r, r if a == b else None,
                                    f"'{nm}' -{r}-> {b}", self.example(r, a, b), "out"))
                    if b not in self.named:  # walk through a nameless node
                        for b2, r2, c in self.edges:
                            if b2 == b and c != a:
                                out.append(View(c, f"(a:{a} {{name:$a}})-[r:{r}]->(:{b})-[:{r2}]->(t:{c})", lab, r,
                                                None, f"'{nm}' -{r}-> {b} -{r2}-> {c}", self.example(r, a, b), "out"))
                if b == lab and a != b:  # incoming
                    out.append(View(a, f"(t:{a})-[r:{r}]->(a:{b} {{name:$a}})", lab, r, None,
                                    f"{a} -{r}-> '{nm}'", self.example(r, a, b), "in"))
                if b == lab and a == b:  # incoming on a same-label relationship
                    out.append(View(a, f"(t:{a})-[r:{r}]->(a:{b} {{name:$a}})", lab, r, r,
                                    f"{a} -{r}-> '{nm}'", self.example(r, a, b), "in"))
                # incoming through a nameless node: (t)-[r]->(:Mid)-[r2]->(anchor)
                if b not in self.named and a != lab:
                    for b2, r2, c in self.edges:
                        if b2 == b and c == lab:
                            out.append(View(a, f"(t:{a})-[r:{r}]->(:{b})-[:{r2}]->(a:{c} {{name:$a}})", lab, r,
                                            None, f"{a} -{r}-> {b} -{r2}-> '{nm}'", self.example(r, a, b), "in"))
            props = [p for p in self.ctx.node_props.get(lab, {}) if p not in SKIP_PROPS]
            if props:
                out.append(View(lab, f"(a:{lab} {{name:$a}})", lab, "", None,
                                f"a property of '{nm}' itself ({', '.join(props[:6])})", "", "self"))
        return out

    # ------------------------------------------------------------------ grounding: run each view first
    def ground(self, db, views: list[View], entities: list[tuple[str, str]], k: int = 3) -> list[View]:
        """Run every view's list query (reads take milliseconds), drop views that return nothing for this entity,
        and attach a preview of real results, so the model chooses by what each option actually returns."""
        same = {}
        kept = []
        for v in views:
            if v.direction == "self" or v.anchor_label is None:
                kept.append(v)
                continue
            nm = same.setdefault(v.anchor_label, next(n for n, l in entities if l == v.anchor_label))
            d = self.disp(v.label)
            try:
                rows = db.execute(f"MATCH {v.pattern} RETURN DISTINCT t.{d} AS x LIMIT 200", {"a": nm}).fetchall()
            except Exception:
                continue
            vals = [str(r["x"]) for r in rows if r["x"] is not None]
            if not vals:
                continue
            v.n = len(vals)
            v.preview = f"{len(vals)}{'+' if len(vals) == 200 else ''} results, e.g. " + ", ".join(
                f"'{x[:40]}'" for x in vals[:k])
            kept.append(v)
        return kept

    # ------------------------------------------------------------------ step 2: forms
    def forms(self, v: View, entities: list[tuple[str, str]]) -> list[str]:
        same = [n for n, l in entities if l == v.anchor_label]
        others = [n for n, l in entities if l == v.label and l != v.anchor_label]
        if v.direction == "self":
            return [f"the {p} of it" for p in self.ctx.node_props.get(v.anchor_label, {}) if p not in SKIP_PROPS]
        if v.anchor_label is None:
            return [f"the {v.label} with the most such links", f"how many {v.label} have no such link"]
        f = [f"list the {v.label} (directly linked)", f"count the {v.label} (a number)"]
        rprops = [p for p in self.ctx.rel_props.get(v.rel, {}) if p not in SKIP_PROPS]
        f += [f"the {p} of these links" + (f" (to '{others[0]}')" if others else "") for p in rprops]
        if len(same) >= 2:
            f.append(f"the {v.label} shared by '{same[0]}' and '{same[1]}'")
        if v.self_rel and len(same) >= 2:
            f.append(f"the shortest chain of {v.self_rel} links from '{same[0]}' to '{same[1]}'")
        if v.self_rel:
            f.append(f"list every {v.label} reachable through 1 to 4 {v.self_rel} links (indirect too)")
        return f

    # ------------------------------------------------------------------ compose
    def compose(self, v: View, form: str, entities: list[tuple[str, str]]) -> Choice:
        d = self.disp(v.label)
        same = [n for n, l in entities if l == v.anchor_label]
        others = [n for n, l in entities if l == v.label and l != v.anchor_label]
        p: dict = {"a": same[0]} if same else {}
        if v.direction == "self":
            prop = form.removeprefix("the ").removesuffix(" of it")
            return Choice(v, form, f"MATCH {v.pattern} RETURN a.{prop}", p)
        if v.anchor_label is None:
            if form.startswith("the "):
                return Choice(v, form, f"MATCH {v.pattern} WITH t, count(*) AS n ORDER BY n DESC LIMIT 1 "
                                       f"RETURN t.{d}", {})
            rel_pat = v.pattern.split("->")[0].split("[r:")[1].rstrip("]-")
            return Choice(v, form, f"MATCH (t:{v.label}) WHERE NOT (t)-[:{rel_pat}]->() RETURN count(t)", {})
        if form.startswith("list the"):
            return Choice(v, form, f"MATCH {v.pattern} RETURN DISTINCT t.{d}", p)
        if form.startswith("count the"):
            return Choice(v, form, f"MATCH {v.pattern} RETURN count(DISTINCT t)", p)
        if "of these links" in form:
            prop = form.removeprefix("the ").split(" of these links")[0]
            pat = v.pattern
            if others:
                p["b"] = others[0]
                pat = pat.replace(f"(t:{v.label})", f"(t:{v.label} {{name:$b}})")
            return Choice(v, form, f"MATCH {pat} RETURN DISTINCT r.{prop}", p)
        if "shared by" in form:
            p["b"] = same[1]
            pat2 = v.pattern.replace("(a:", "(b:").replace("$a", "$b").replace("[r:", "[:")
            return Choice(v, form, f"MATCH {v.pattern} MATCH {pat2} RETURN DISTINCT t.{d}", p)
        if "shortest chain" in form:
            p["b"] = same[1]
            lab = v.anchor_label
            return Choice(v, form, f"MATCH p = SHORTEST 1 (:{lab} {{name:$a}})-[:{v.self_rel}]->+(:{lab} {{name:$b}}) "
                                   f"RETURN [n IN nodes(p) | n.{d}]", p)
        if "reachable" in form:
            lab = v.anchor_label
            hop = (f"(a:{lab} {{name:$a}})-[:{v.self_rel}*1..4]->(t:{lab})" if v.direction == "out"
                   else f"(t:{lab})-[:{v.self_rel}*1..4]->(a:{lab} {{name:$a}})")
            return Choice(v, form, f"MATCH {hop} RETURN DISTINCT t.{d}", p)
        raise ValueError(f"unknown form: {form}")

    # ------------------------------------------------------------------ prompts
    @staticmethod
    def view_prompt(question: str, views: list[View], entities: list[tuple[str, str]]) -> str:
        found = ", ".join(f"{lab} '{n}'" for n, lab in entities) or "none"
        opts = "\n".join(f"- {v.text}" + (f"   [{v.preview}]" if v.preview else
                                           (f"   (e.g. {v.example})" if v.example else "")) for v in views)
        return ("Which part of the graph does this question ask about? Pick one option, copied exactly, or "
                "\"none of these\". Do not answer the question.\n\n"
                f"Question: {question}\nNames found in the graph: {found}\n\nOptions:\n{opts}\n- none of these")

    @staticmethod
    def form_prompt(question: str, view: View, forms: list[str]) -> str:
        opts = "\n".join(f"- {f}" for f in forms)
        return ("What should the answer be? Pick one option, copied exactly. Do not answer the question.\n\n"
                f"Question: {question}\nPart of the graph: {view.text}\n\nOptions:\n{opts}")
