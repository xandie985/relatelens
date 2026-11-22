import pytest

pytest.importorskip("pcst_fast")

from relatelens import RelateLens  # noqa: E402
from relatelens.evidence import explain, personalized_pagerank  # noqa: E402
from relatelens.runner import Runner  # noqa: E402

from .test_pipeline import ScriptedLLM  # noqa: E402


def test_ppr_concentrates_on_seed_neighbourhood():
    # path 0-1-2-3-4, seed 0: scores decrease along the path
    p = personalized_pagerank(5, [(0, 1), (1, 2), (2, 3), (3, 4)], [0])
    assert p[0] > p[1] > p[2] > p[3] > p[4]


def test_two_hop_evidence_connects_question_and_answer(graph_path, ctx):
    with Runner(graph_path) as run:
        ev = explain(run.run, ctx, [("Shredder", "Character")], [["Raphael"]])
    assert set(ev.triples()) == {"(Shredder:Character)-[:killedBy]->(Splinter:Character)",
                                 "(Splinter:Character)-[:hasStudent]->(Raphael:Character)"}
    assert ev.missing_seeds == [] and len(ev.seeds) == 2
    assert "killedBy" in ev.to_mermaid() and ev.to_dict()["edges"]


def test_pipeline_evidence(graph_path):
    llm = ScriptedLLM("MATCH (p:Player)-[:playsFor]->(:Team {name: 'New York Knicks'}) RETURN p.name")
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Who played for the New York Knicks?")
        ev = lens.evidence(ans)
    assert "(Mike James:Player)-[:playsFor]->(New York Knicks:Team)" in ev.triples()


def test_prune_leaves_keeps_only_terminal_leaves():
    from relatelens.evidence import _prune_leaves

    edges = [("a", "r", "b"), ("b", "r", "c"), ("c", "r", "x"), ("x", "r", "y")]
    assert _prune_leaves(edges, {"a", "c"}) == [("a", "r", "b"), ("b", "r", "c")]


def test_pcst_fast_self_check_passes():
    from relatelens.evidence import _pcst

    assert _pcst() is not None
