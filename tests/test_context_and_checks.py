from relatelens import checks, link
from relatelens.context import simple_type


def test_simple_type():
    assert simple_type("LIST<STRING NOT NULL> NOT NULL") == "list[str]"
    assert simple_type("FLOAT NOT NULL") == "float"
    assert simple_type("INTEGER") == "int"


def test_introspected_schema(ctx):
    assert set(ctx.node_props) == {"Team", "Position", "Player", "Character"}
    assert ctx.node_props["Player"]["height_cm"] == "float"
    assert ctx.rel_props["playsFor"] == {"start_year": "int"}
    assert ctx.rel_pairs["playsFor"] == {("Player", "Team")}
    assert ctx.rel_pairs["killedBy"] == {("Character", "Character")}


def test_grounding_facts(ctx):
    assert ctx.dup_names == {"Player": (1, 2)}
    assert ctx.enums[("Player", "handedness")] == ["left", "right"]
    # same-label relationships get real example edges, so direction is unambiguous
    assert ("Character", "Splinter", "Character", "Raphael") in ctx.edge_examples["hasStudent"]
    hints = ctx.hints_text()
    assert "Splinter hasStudent Raphael" in hints and "Names are NOT unique" in hints


def test_temporal_interval_hint_when_start_end_present(tmp_path):
    import relate
    from relatelens import GraphContext

    p = str(tmp_path / "t.rl")
    db = relate.connect(p)
    db.execute("CREATE (a:Person {name: 'A'})-[:worksAt {start_year: 2020, end_year: 2022}]->(c:Org {name: 'C'})")
    db.commit()
    db.close()
    c = GraphContext.from_db(p)
    assert "Temporal intervals on :worksAt (start_year, end_year)" in c.hints_text()


def test_linking(ctx):
    links = link("Which players played for the Chicago Bulls as a point guard?", ctx)
    assert ("Chicago Bulls", "Team") in links.entities
    assert ("point guard", "Position") in links.entities


def test_partial_name_overlinking_guard():
    from relatelens import GraphContext

    big_ctx = GraphContext(
        path=":memory:",
        node_props={"Character": {"name": "str"}},
        rel_props={},
        rel_pairs={},
        names_by_label={"Character": ["Raphael", "Splinter", "Shredder"] + [f"Char{i}" for i in range(60)]},
    )
    # 'Raphael' followed by an unmatched capitalized surname ('Sanzio') should not over-link 'Raphael'
    links = link("Which characters were created by Raphael Sanzio?", big_ctx)
    assert ("Raphael", "Character") not in links.entities
    # Sentence-initial question word 'Do' must NOT suppress 'Splinter'
    links2 = link("Do Splinter and Shredder fight?", big_ctx)
    assert ("Splinter", "Character") in links2.entities and ("Shredder", "Character") in links2.entities


def test_fuzzy_linking(ctx):
    links = link("How tall is Micheal Jordan on the Chicago Bull?", ctx)
    assert ("Michael Jordan", "Player") in links.entities
    assert ("Chicago Bulls", "Team") in links.entities


def test_schema_issues(ctx):
    assert checks.schema_issues("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name, t.name", ctx) == []
    assert any("Unknown node label :Baller" in i for i in checks.schema_issues("MATCH (n:Baller) RETURN n", ctx))
    assert any("Unknown relationship type" in i for i in
               checks.schema_issues("MATCH (p:Player)-[:scoredFor]->(t:Team) RETURN p", ctx))
    assert any("Direction reversed" in i for i in
               checks.schema_issues("MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p", ctx))
    assert any("Property shoe_size" in i for i in checks.schema_issues("MATCH (p:Player) RETURN p.shoe_size", ctx))
    assert any("whole node p" in i for i in
               checks.schema_issues("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p", ctx))


def test_value_issues_suggest_real_names(ctx):
    issues = checks.value_issues("MATCH (t:Team {name: 'Chicago Bull'}) RETURN t", ctx)
    assert issues and "'Chicago Bulls'" in issues[0]
    assert checks.value_issues("MATCH (p:Player) WHERE p.handedness = 'ambidextrous' RETURN p", ctx)
    assert checks.value_issues("MATCH (t:Team {name: 'Chicago Bulls'}) RETURN t", ctx) == []


def test_cross_match():
    bad = "MATCH (:Player)-[:playsFor]->(t:Team {name: 'X'}) MATCH (:Player)-[:playsPosition]->(p:Position) RETURN p.name"
    good = "MATCH (pl:Player)-[:playsFor]->(t:Team {name: 'X'}) MATCH (pl)-[:playsPosition]->(p:Position) RETURN p.name"
    anchored_cmp = "MATCH (a:Player {name: 'Michael Jordan'}) MATCH (b:Player {name: 'Scottie Pippen'}) RETURN a.height_cm - b.height_cm"
    assert checks.cross_match_issues(bad)
    assert checks.cross_match_issues(good) == []
    assert checks.cross_match_issues(anchored_cmp) == []
    assert checks.cross_match_issues("MATCH (p:Player) WITH p MATCH (p)-[:playsFor]->(t) RETURN t.name") == []


def test_cross_match_after_single_row():
    # An aggregate-only WITH leaves one row: re-matching from scratch is not a cross product (DeepSeek V4.1, 2026-12-04)
    top = ("MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) MATCH (p)-[r:receivesAward]->(:Award) "
           "WITH p, count(DISTINCT r) AS awardCount WITH max(awardCount) AS maxAwards "
           "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) MATCH (p)-[r:receivesAward]->(:Award) "
           "WITH p, count(DISTINCT r) AS awardCount, maxAwards WHERE awardCount = maxAwards RETURN p.name")
    assert checks.cross_match_issues(top) == []
    assert checks.cross_match_issues("MATCH (t:Team) WITH count(*) * 2 AS n, collect({x: t.name}) AS xs "
                                     "MATCH (p:Player) RETURN p.name, n") == []
    assert checks.cross_match_issues("MATCH (t:Team) WITH CASE WHEN max(t.founded) > 1950 THEN 'new' ELSE 'old' END AS k "
                                     "MATCH (p:Player) RETURN p.name, k") == []
    assert checks.cross_match_issues("MATCH (t:Team)<-[:playsFor]-(p) WITH t, count(p) AS n ORDER BY n DESC LIMIT 1 "
                                     "MATCH (c:Coach) RETURN t.name, c.name") == []
    # Still flagged: grouping keys keep many rows, and LIMIT above 1 is not one row
    assert checks.cross_match_issues("MATCH (t:Team) WITH t, count(*) AS c MATCH (p:Position) RETURN t.name, p.name")
    assert checks.cross_match_issues("MATCH (t:Team) WITH t.name AS name, max(t.founded) AS f MATCH (p:Position) RETURN name")
    assert checks.cross_match_issues("MATCH (t:Team) WITH t LIMIT 5 MATCH (p:Position) RETURN t.name, p.name")
    # A MATCH after the single row brings many rows back, so a third unconnected MATCH is still a cross product
    assert checks.cross_match_issues("MATCH (t:Team) WITH count(t) AS n MATCH (p:Player) MATCH (c:Coach) RETURN n, p, c")


def test_explain_empty_two_phase(graph_path, ctx):
    from relatelens.runner import Runner

    with Runner(graph_path) as run:
        # Phase 1: hop 2 empties it (Michael Jordan plays shooting guard, not point guard)
        q_topo = ("MATCH (p:Player {name: 'Michael Jordan'})-[:playsFor]->(t:Team)"
                  "-[:playsPosition]->(pos:Position) RETURN pos.name")
        notes_topo = checks.explain_empty(q_topo, ctx, run.run)
        assert any("Empty at hop 2" in n for n in notes_topo)

        # Phase 2: filter conjunct causes empty result
        q_filter = "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) WHERE p.height_cm > 250 RETURN p.name"
        notes_filter = checks.explain_empty(q_filter, ctx, run.run)
        assert any("WHERE p.height_cm > 250 matched 0 rows" in n for n in notes_filter)

        # Phase 2 likely_empty: each conjunct > 0 individually, conjunction == 0
        q_likely = "MATCH (p:Player) WHERE p.handedness = 'left' AND p.height_cm > 190 RETURN p.name"
        notes_likely = checks.explain_empty(q_likely, ctx, run.run)
        assert any("Likely empty:" in n for n in notes_likely)


def test_name_grouping_is_data_aware(ctx):
    q = "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) RETURN p.name, count(*) AS n"
    assert checks.name_grouping_risks(q, ctx)
    # result containing the shared name -> issue; result without it -> no issue
    assert checks.name_grouping_issues(q, [["Mike James", 2]], ctx)
    assert checks.name_grouping_issues(q, [["Michael Jordan", 1]], ctx) == []
    node_grouped = "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) WITH p, count(*) AS n RETURN p.name, n"
    assert checks.name_grouping_risks(node_grouped, ctx) == []


def test_anchored_cross_product_is_not_an_issue():
    assert checks.anchored_cross_product("MATCH (n:Player {name: 'A'}), (m:Player {name: 'B'}) RETURN n.name")
    assert not checks.anchored_cross_product("MATCH (n:Player {name: 'A'}), (m:Team) RETURN n.name, m.name")
    assert not checks.anchored_cross_product("MATCH (n:Player) RETURN n")
    notif = {"ok": True, "notifications": [{"gql_status": "03N90", "description": "cross product"}]}
    assert checks.explain_issues(notif, "MATCH (n:Player {name: 'A'}), (m:Player {name: 'B'}) RETURN n") == []
    assert checks.explain_issues(notif, "MATCH (n:Player), (m:Team) RETURN n")


def test_temporal_accessor_warning_is_ignored():
    year = {"ok": True, "notifications": [{"gql_status": "01N52", "description": "The property key `year` does not exist in this database."}]}
    assert checks.explain_issues(year, "MATCH (n) WHERE n.date.year = 1988 RETURN n") == []
    shoe = {"ok": True, "notifications": [{"gql_status": "01N52", "description": "The property key `shoe` does not exist in this database."}]}
    assert checks.explain_issues(shoe, "MATCH (n) RETURN n.shoe")


def test_map_key_access_warning_is_ignored():
    # Relate's EXPLAIN flags `e.player` / `e.awardCount` as unknown property keys though the query runs (2026-12-04)
    def warn(*keys):
        return {"ok": True, "notifications": [
            {"gql_status": "01N52", "description": f"The property key `{k}` does not exist in this database."} for k in keys]}
    q = ("MATCH (p:Player)-[:receivesAward]->(a:Award) WITH p, count(a) AS c "
         "WITH collect({player: p, awardCount: c}) AS rows UNWIND rows AS e RETURN e.player.name, e.awardCount")
    assert checks.explain_issues(warn("awardCount", "player"), q) == []
    proj = "MATCH (p:Player) WITH p {.name, `total`: 3} AS m RETURN m.total"
    assert checks.explain_issues(warn("total"), proj) == []
    # Keys of property maps in patterns must exist in the graph, so a misspelt one is still reported
    assert checks.explain_issues(warn("nmae"), "MATCH (p:Player {nmae: 'X'}) RETURN p")
    assert checks.explain_issues(warn("nmae"), "MATCH (p:Player)-[r:playsFor {nmae: 'X'}]->(t) RETURN p")
    assert checks.explain_issues(warn("nmae"), "MATCH (p:Player) WHERE p.nmae = 'x' RETURN {name: p.name}")
    # A key name that only appears inside a string is not a map key
    assert checks.explain_issues(warn("player"), "MATCH (p:Player) WHERE p.name = '{player: 1}' RETURN p.player")
    assert checks.map_literal_keys("RETURN {a: 1, b: {c: 2}}") == {"a", "b", "c"}
    assert checks.map_literal_keys("UNWIND [{a: 1}] AS x RETURN collect({b: x}), size(collect({c: 1}))") == {"a", "b", "c"}
    assert checks.map_literal_keys("MATCH (p) WHERE COUNT { MATCH (p)-[:R]->(t:Team {name: 'X'}) } > 1 "
                                   "AND EXISTS { (p)-[{since: 1}]->() } RETURN p") == set()
    assert checks.map_literal_keys("MATCH ({name: 'a'})<-[:R]-(b) RETURN b") == set()


def test_role_direction_and_pinned_count_checks(ctx):
    assert checks.role_direction_issues(
        "MATCH (killer:Character)-[:killedBy]->(victim:Character) RETURN killer.name", ctx
    )
    assert checks.role_direction_issues(
        "MATCH (student:Character)-[:hasStudent]->(teacher:Character) RETURN student.name", ctx
    )
    assert checks.role_direction_issues(
        "MATCH (victim:Character)-[:killedBy]->(killer:Character) RETURN killer.name", ctx
    ) == []
    assert checks.pinned_count_issues(
        "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) WITH p, count(DISTINCT t) AS n RETURN p.name, n",
        ctx,
    )
    assert checks.pinned_count_issues(
        "MATCH (p:Player)-[:playsFor]->(t:Team) WHERE t.name IN ['Chicago Bulls', 'New York Knicks'] "
        "WITH p, count(DISTINCT t) AS n RETURN p.name, n",
        ctx,
    ) == []


def test_pinned_count_only_flags_counts_that_are_always_one(ctx):
    """count(t) over rows of a pinned t is a real count (381 Bulls players); only DISTINCT or per-other-node groups are 1."""
    bulls = "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) "
    for ok in (bulls + "RETURN count(t)",
               bulls + "RETURN t.name, count(t) AS players",
               "MATCH (p:Player)-[:playsFor]->(t:Team) WHERE t.name = 'Chicago Bulls' RETURN count(t)"):
        assert checks.pinned_count_issues(ok, ctx) == [], ok
    for bad in (bulls + "RETURN count(DISTINCT t)",
                bulls + "RETURN p.name, count(t) AS n",
                "MATCH (p:Player)-[:playsFor]->(t:Team) WHERE t.name = 'Chicago Bulls' WITH p, count(t) AS n RETURN p.name, n"):
        assert checks.pinned_count_issues(bad, ctx), bad
