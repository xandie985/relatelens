from relatelens import Completion, RelateLens
from relatelens.cli import main
from relatelens.llm import extract_cypher


class ScriptedLLM:
    """Returns canned replies in order and records the prompts it was given."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> Completion:
        self.prompts.append(prompt)
        return Completion(self.replies.pop(0), {"in": len(prompt) // 4, "out": 10}, 0.01)


def test_extract_cypher():
    assert extract_cypher("```cypher\nMATCH (n) RETURN n;\n```") == "MATCH (n) RETURN n"
    assert extract_cypher("<think>hmm</think>MATCH (n) RETURN n") == "MATCH (n) RETURN n"


def test_answers_without_repair(graph_path):
    llm = ScriptedLLM("MATCH (p:Player)-[:playsFor]->(:Team {name: 'Chicago Bulls'}) RETURN p.name AS player")
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Who played for the Chicago Bulls?")
    assert ans.status == "ok" and not ans.repaired
    assert sorted(r[0] for r in ans.rows) == ["Michael Jordan", "Mike James", "Scottie Pippen"]
    prompt = llm.prompts[0]
    assert "'Chicago Bulls' (:Team)" in prompt          # linking
    assert "Splinter hasStudent Raphael" in prompt       # example edges
    assert "(:Player)-[:playsFor {start_year: int}]->(:Team)" in prompt  # introspected schema


def test_repairs_wrong_name_and_direction(graph_path):
    llm = ScriptedLLM(
        "MATCH (t:Team {name: 'Bulls'})-[:playsFor]->(p:Player) RETURN p.name",
        "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) RETURN p.name",
    )
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Who played for the Bulls?")
    assert ans.repaired and ans.status == "ok" and len(ans.rows) == 3
    first = " ".join(ans.attempts[0].issues)
    assert "Direction reversed" in first and "'Chicago Bulls'" in first
    assert "Checking it against the database found these problems" in llm.prompts[1]


def test_repairs_name_grouping_after_execution(graph_path):
    llm = ScriptedLLM(
        "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) RETURN p.name, count(*) AS n",
        "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) WITH p, count(*) AS n RETURN p.name, n",
    )
    with RelateLens(graph_path, llm) as lens:
        ans = lens.ask("Point guards and how many positions each plays")
    assert ans.repaired
    assert "shared name" in ans.attempts[0].issues[0]
    assert ans.rows == [["Mike James", 1], ["Mike James", 1]]


def test_gives_up_after_max_repairs(graph_path):
    llm = ScriptedLLM(*["MATCH (n:Baller) RETURN n"] * 3)
    with RelateLens(graph_path, llm, max_repairs=2) as lens:
        ans = lens.ask("anything")
    assert len(ans.attempts) == 3 and ans.unresolved_issues and ans.llm_calls == 3


def test_cli_check(graph_path, capsys):
    assert main(["check", graph_path, "MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name"]) == 0
    assert main(["check", graph_path, "MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name"]) == 1
    assert "Direction reversed" in capsys.readouterr().out
