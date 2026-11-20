from relatelens import RelateLens, checks
from relatelens.runner import Runner

from .test_pipeline import ScriptedLLM

WRONG = "MATCH (:Character {name: 'Splinter'})<-[:hasStudent]-(s:Character) RETURN s.name"
RIGHT = "MATCH (:Character {name: 'Splinter'})-[:hasStudent]->(s:Character) RETURN s.name"


def test_flipped_variants_only_for_same_label_relationships(ctx):
    flips = checks.flipped_variants(WRONG, ctx)
    assert [(rt, lab) for rt, lab, _ in flips] == [("hasStudent", "Character")]
    assert "-[:hasStudent]->" in flips[0][2] and "'Splinter'" in flips[0][2]
    assert checks.flipped_variants("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p", ctx) == []


def test_direction_issue_on_empty_result(graph_path, ctx):
    with Runner(graph_path) as run:
        res = run.run(WRONG)
        assert res["rows"] == []
        issues = checks.direction_issues(WRONG, res["rows"], ctx, run.run)
        assert issues and "reversed it returns 1" in issues[0] and "Splinter hasStudent Raphael" in issues[0]
        assert checks.direction_issues(RIGHT, run.run(RIGHT)["rows"], ctx, run.run) == []


def test_pipeline_repairs_direction(graph_path):
    llm = ScriptedLLM(WRONG, RIGHT)
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Who are Splinter's students?")
    assert ans.repaired and ans.rows == [["Raphael"]]
