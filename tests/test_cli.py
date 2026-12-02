"""`relatelens check` as a CI linter: files, directories, JSON and exit codes (no LLM)."""
import json

from relatelens.cli import main, split_statements


def test_split_statements_ignores_semicolons_in_strings_and_comments():
    text = ("// header; comment\n"
            "MATCH (p:Player {name: 'a;b'})\nRETURN p.name;\n"
            "/* block;\n comment */\n"
            "MATCH (t:Team) RETURN t.name  ;\n"
            "MATCH (n) RETURN \"x;y\"")
    assert split_statements(text) == [
        (2, "MATCH (p:Player {name: 'a;b'})\nRETURN p.name"),
        (6, "MATCH (t:Team) RETURN t.name"),
        (7, 'MATCH (n) RETURN "x;y"'),
    ]
    assert split_statements("// only a comment\n") == []


def test_check_lints_a_directory_and_reports_lines(graph_path, tmp_path, capsys):
    (tmp_path / "ok.cypher").write_text("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name;\n")
    (tmp_path / "bad.cql").write_text("\n\nMATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name;\n")
    (tmp_path / "notes.txt").write_text("MATCH (x:Nope) RETURN x")  # not a Cypher file: ignored
    assert main(["check", graph_path, "-f", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert f"{tmp_path / 'bad.cql'}:3:" in out and "Direction reversed" in out
    assert "2 queries checked, 1 with issues." in out


def test_check_json_and_clean_exit(graph_path, tmp_path, capsys):
    f = tmp_path / "q.cypher"
    f.write_text("MATCH (p:Player {name: $name}) RETURN p.height_cm;")
    assert main(["check", graph_path, "-f", str(f), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["checked"] == 1 and data["with_issues"] == 0 and data["results"][0]["line"] == 1


def test_check_usage_errors(graph_path, tmp_path, capsys):
    assert main(["check", graph_path]) == 2
    assert main(["check", graph_path, "-f", str(tmp_path / "missing.cypher")]) == 2
