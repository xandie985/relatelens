from relatelens import Completion, RelateLens, checks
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
    # unpaired fences (common with small models): a closing fence with no opening one, and the reverse
    assert extract_cypher("MATCH (n) RETURN n.name\n```") == "MATCH (n) RETURN n.name"
    assert extract_cypher("MATCH (n) RETURN n\n```\nThis returns all nodes.") == "MATCH (n) RETURN n"
    assert extract_cypher("```cypher\nMATCH (n) RETURN n;") == "MATCH (n) RETURN n"
    assert extract_cypher("Here it is:\n```cql\nMATCH (n) RETURN n\n```\nDone.") == "MATCH (n) RETURN n"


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


def test_repeated_rows_are_deduplicated_by_node(graph_path, ctx):
    """Several paths to the same node repeat rows; de-duplicate per node, never merge nodes that share a name."""
    q = "MATCH (p:Player)-[:playsPosition]->(pos:Position) RETURN pos.name"
    with RelateLens(graph_path, ScriptedLLM(q)) as lens:
        ans = lens.ask("Which positions do players play?")
    assert sorted(ans.rows) == [["point guard"], ["shooting guard"]]
    assert "WITH DISTINCT pos" in ans.cypher and ans.attempts[0].cypher == q
    assert ans.llm_calls == 1 and not ans.repaired and "Removed 2 repeated row(s)" in ans.notes[0]

    rows4 = [["point guard"], ["point guard"], ["shooting guard"], ["shooting guard"]]
    assert checks.dedupe_rewrite(q + " ORDER BY pos.name", rows4, ctx).endswith("RETURN pos.name ORDER BY pos.name")
    for skip in ("MATCH (p:Player)-[:playsPosition]->(pos:Position) RETURN DISTINCT pos.name",
                 "MATCH (p:Player)-[:playsPosition]->(pos:Position) RETURN pos.name, count(p) AS n",
                 "MATCH (p:Player)-[r:playsFor]->(t:Team) RETURN t.name, r.start_year"):
        assert checks.dedupe_rewrite(skip, rows4, ctx) is None, skip
    assert checks.dedupe_rewrite(q, [["a"], ["b"]], ctx) is None  # nothing repeated

    # two Mike James nodes: the rewrite keeps one row per node, so nothing is dropped and the answer stands
    shared = "MATCH (p:Player {name: 'Mike James'})-[:playsPosition]->(:Position) RETURN p.name"
    with RelateLens(graph_path, ScriptedLLM(shared)) as lens:
        ans = lens.ask("Which players named Mike James play a position?")
    assert ans.rows == [["Mike James"], ["Mike James"]] and ans.cypher == shared
