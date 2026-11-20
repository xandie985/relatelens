from relatelens import RelateLens
from relatelens.checks import bindings
from relatelens.disambiguate import augment

from .test_pipeline import ScriptedLLM


def test_augment_adds_description_after_shared_name(ctx):
    q = "MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name AS player, t.name ORDER BY player"
    q2, added = augment(q, ctx, bindings(q, ctx)[0])
    assert "p.name AS player, p.description AS __about_0, t.name ORDER BY player" in q2
    assert added == [(0, "Player")]          # Team names are unique, so t.name is left alone


def test_augment_ignores_string_literals_and_unions(ctx):
    q = "MATCH (p:Player {name: 'RETURN, LIMIT'}) RETURN p.name"
    q2, _ = augment(q, ctx, bindings(q, ctx)[0])
    assert q2.startswith("MATCH (p:Player {name: 'RETURN, LIMIT'}) RETURN") and "p.description" in q2
    assert augment("MATCH (p:Player) RETURN p.name UNION MATCH (p:Player) RETURN p.name", ctx, {"p": "Player"}) is None


def test_answer_rows_are_disambiguated(graph_path):
    llm = ScriptedLLM("MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) RETURN p.name AS player")
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Who plays point guard?")
    assert ans.rows == [["Mike James"], ["Mike James"]]
    assert sorted(d[0] for d in ans.row_details) == ["basketball player (born 1975)", "basketball player (born 1990)"]
    assert ans.notes == []


def test_unique_names_get_no_details(graph_path):
    llm = ScriptedLLM("MATCH (p:Player)-[:playsPosition]->(:Position {name: 'shooting guard'}) RETURN p.name")
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Who plays shooting guard?")
    assert ans.row_details is None and ans.notes == []
