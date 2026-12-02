import json

import anyio
import pytest

pytest.importorskip("mcp")

from relatelens.mcp_server import build_server  # noqa: E402

from .test_pipeline import ScriptedLLM  # noqa: E402


def _call(server, name, args):
    async def go():
        return await server.call_tool(name, args)
    res = anyio.run(go)
    assert not res.is_error, res.content
    if res.structured_content is not None:
        sc = res.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    text = res.content[0].text
    try:
        return json.loads(text)
    except ValueError:
        return text


def test_lists_read_only_tools(graph_path):
    server = build_server(graph_path, ScriptedLLM())
    tools = anyio.run(server.list_tools)
    names = {t.name for t in tools}
    assert names == {"schema", "check", "run", "explain_empty", "ask"}
    assert all(t.annotations.read_only_hint for t in tools)


def test_schema_check_run_ask(graph_path):
    llm = ScriptedLLM("MATCH (p:Player)-[:playsFor]->(:Team {name: 'Chicago Bulls'}) RETURN p.name AS player")
    server = build_server(graph_path, llm)
    assert "Splinter hasStudent Raphael" in _call(server, "schema", {})
    bad = _call(server, "check", {"cypher": "MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name"})
    assert bad["ok"] is False and "Direction reversed" in bad["issues"][0]
    ran = _call(server, "run", {"cypher": "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'New York Knicks'}) RETURN p.name"})
    assert ran["executed"] and ran["rows"] == [["Mike James"]]
    blocked = _call(server, "run", {"cypher": "MATCH (n:Baller) RETURN n"})
    assert blocked["executed"] is False
    empty = _call(server, "explain_empty", {
        "cypher": "MATCH (p:Player) WHERE p.handedness = 'left' AND p.height_cm > 190 RETURN p.name"
    })
    assert empty["ok"] is True and any("Likely empty:" in n for n in empty["notes"])
    ans = _call(server, "ask", {"question": "Who played for the Bulls?"})
    assert ans["status"] == "ok" and ans["row_count"] == 3
