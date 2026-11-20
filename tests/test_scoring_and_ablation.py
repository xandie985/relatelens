from relatelens import RelateLens
from relatelens.scoring import mcnemar_exact, rows_match, rows_match_lenient

from .test_pipeline import ScriptedLLM


def test_rows_match():
    assert rows_match([["a", 1], ["b", 2]], [["b", 2], ["a", 1]])
    assert rows_match([[1, "a"]], [["a", 1]])                 # column order ignored
    assert not rows_match([["a"]], [["a"], ["a"]])            # duplicates count
    assert rows_match([[3.0]], [[3]])


def test_rows_match_lenient_accepts_extra_column():
    assert not rows_match([["Boeing 737", 28.9]], [["Boeing 737"]])
    assert rows_match_lenient([["Boeing 737", 28.9]], [["Boeing 737"]])
    assert not rows_match_lenient([["Anson", 17.2]], [["Boeing 737"]])


def test_mcnemar():
    assert mcnemar_exact(0, 0) == 1.0
    assert abs(mcnemar_exact(23, 3) - 2 * 2952 / 2 ** 26) < 1e-12   # = 8.8e-5
    assert abs(mcnemar_exact(13, 2) - 0.007385) < 1e-5


def test_baseline_arm_skips_linking_checks_and_repair(graph_path):
    llm = ScriptedLLM("MATCH (t:Team {name: 'Bulls'})-[:playsFor]->(p:Player) RETURN p.name")
    with RelateLens(graph_path, llm, hints=False, linking=False, checks=False, postcheck=False, max_repairs=0) as lens:
        ans = lens.ask("Who played for the Bulls?")
    assert ans.llm_calls == 1 and not ans.repaired and ans.status == "empty"
    assert "exist in the graph" not in llm.prompts[0] and "example edges" not in llm.prompts[0]
