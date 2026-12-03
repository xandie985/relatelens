import json
import shutil

from relatelens import Completion, RelateLens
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


def test_eval_resumes_from_corrupt_checkpoint_and_updates_runs_md(tmp_path, graph_path, monkeypatch):
    import scripts.eval_cypherbench as ev

    graphs_dir = tmp_path / "graphs"
    graphs_dir.mkdir()
    shutil.copy2(graph_path, graphs_dir / "nba.rl")

    q_file = tmp_path / "questions.json"
    q_file.write_text(json.dumps([
        {
            "qid": "q1",
            "graph": "nba",
            "nl_question": "Who played for the Chicago Bulls?",
            "gold_cypher": "MATCH (p:Player)-[:playsFor]->(:Team {name: 'Chicago Bulls'}) RETURN p.name",
            "answer_json": json.dumps([["Michael Jordan"], ["Mike James"], ["Scottie Pippen"]]),
        },
        {
            "qid": "q2",
            "graph": "nba",
            "nl_question": "Who played for the New York Knicks?",
            "gold_cypher": "MATCH (p:Player)-[:playsFor]->(:Team {name: 'New York Knicks'}) RETURN p.name",
            "answer_json": json.dumps([["Mike James"]]),
        },
    ]))

    out_dir = tmp_path / "results"
    out_dir.mkdir()
    rec_path = out_dir / "demo_run.jsonl"
    base_rec = {
        "status": "ok", "cypher": "MATCH (n) RETURN n", "n_rows": 3, "correct": True,
        "correct_lenient": True, "repaired": False, "attempts": [], "llm_calls": 1,
        "usage": {"in": 50}, "llm_seconds": 0.1, "error": None, "graph": "nba",
        "question": "Who played for the Chicago Bulls?", "gold_cypher": "MATCH ...",
        "endpoint": "http://mock1:9931/v1", "model": "m1",
    }
    # Write q1 (both arms), q2 (baseline only), plus a truncated corrupt trailing line
    rec_path.write_text(
        json.dumps({**base_rec, "qid": "q1", "arm": "baseline"}) + "\n"
        + json.dumps({**base_rec, "qid": "q1", "arm": "full"}) + "\n"
        + json.dumps({**base_rec, "qid": "q2", "arm": "baseline", "n_rows": 1}) + "\n"
        + '{"qid": "q2", "arm": "full", "status": "trunc'
    )

    calls: list[str] = []

    class FakeLLM:
        def __init__(self, base_url=None, model=None, **_kwargs):
            self.model = model or "fake"

        def complete(self, prompt: str) -> Completion:
            calls.append(prompt)
            return Completion("MATCH (p:Player)-[:playsFor]->(:Team {name: 'New York Knicks'}) RETURN p.name",
                              {"in": 60, "out": 15}, 0.05)

    monkeypatch.setattr(ev, "OpenAICompatLLM", FakeLLM)
    log_md = tmp_path / "RUNS.md"
    args = [
        "--questions", str(q_file), "--graphs", str(graphs_dir), "--domains", "nba",
        "--arms", "baseline,full", "--endpoints", "http://mock1:9931/v1|m1,http://mock2:1111/v1|m2",
        "--workers", "2", "--out", str(out_dir), "--log-md", str(log_md), "--tag", "demo_run",
    ]
    assert ev.main(args) == 0
    # Only (q2, "full") should have been invoked
    assert len(calls) == 1
    lines = [json.loads(l) for l in rec_path.read_text().splitlines() if l.strip()]
    assert len(lines) == 4
    summary = json.loads((out_dir / "demo_run_summary.json").read_text())
    assert summary["n_questions"] == 2
    assert summary["status_info"]["status"] == "COMPLETED"
    assert summary["status_info"]["is_complete"] is True
    md = log_md.read_text()
    assert "### Run: `demo_run`" in md and "COMPLETED" in md and "m1" in md

    # Now mark (q2, full) as an error and verify --retry-errors re-runs ONLY that 1 item
    lines[-1]["status"] = "error"
    lines[-1]["error"] = "temporary failure"
    rec_path.write_text("".join(json.dumps(r) + "\n" for r in lines))
    calls.clear()
    assert ev.main(args + ["--retry-errors"]) == 0
    assert len(calls) == 1
    refreshed = [json.loads(l) for l in rec_path.read_text().splitlines() if l.strip()]
    assert len(refreshed) == 4 and all(r["status"] == "ok" for r in refreshed)

    # an empty --log-md disables the ledger instead of trying to read the current directory
    md_before = log_md.read_text()
    assert ev.main(args[:-4] + ["--log-md", "", "--tag", "demo_run"]) == 0
    assert log_md.read_text() == md_before
