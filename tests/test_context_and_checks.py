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


def test_linking(ctx):
    links = link("Which players played for the Chicago Bulls as a point guard?", ctx)
    assert ("Chicago Bulls", "Team") in links.entities
    assert ("point guard", "Position") in links.entities


def test_schema_issues(ctx):
    assert checks.schema_issues("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name, t.name", ctx) == []
    assert any("Unknown node label :Baller" in i for i in checks.schema_issues("MATCH (n:Baller) RETURN n", ctx))
    assert any("Unknown relationship type" in i for i in
               checks.schema_issues("MATCH (p:Player)-[:scoredFor]->(t:Team) RETURN p", ctx))
    assert any("Direction reversed" in i for i in
               checks.schema_issues("MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p", ctx))
    assert any("Property shoe_size" in i for i in checks.schema_issues("MATCH (p:Player) RETURN p.shoe_size", ctx))


def test_value_issues_suggest_real_names(ctx):
    issues = checks.value_issues("MATCH (t:Team {name: 'Chicago Bull'}) RETURN t", ctx)
    assert issues and "'Chicago Bulls'" in issues[0]
    assert checks.value_issues("MATCH (p:Player) WHERE p.handedness = 'ambidextrous' RETURN p", ctx)
    assert checks.value_issues("MATCH (t:Team {name: 'Chicago Bulls'}) RETURN t", ctx) == []


def test_cross_match():
    bad = "MATCH (:Player)-[:playsFor]->(t:Team {name: 'X'}) MATCH (:Player)-[:playsPosition]->(p:Position) RETURN p.name"
    good = "MATCH (pl:Player)-[:playsFor]->(t:Team {name: 'X'}) MATCH (pl)-[:playsPosition]->(p:Position) RETURN p.name"
    assert checks.cross_match_issues(bad)
    assert checks.cross_match_issues(good) == []
    assert checks.cross_match_issues("MATCH (p:Player) WITH p MATCH (p)-[:playsFor]->(t) RETURN t") == []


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
