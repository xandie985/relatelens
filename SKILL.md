---
name: relatelens
description: Grounded, self-repairing Text2Cypher and query-verification toolkit for Relate (.rl) graph databases. Use when querying any Relate .rl file safely from a coding agent via MCP or CLI.
---

# RelateLens Skill

Use RelateLens whenever you need to inspect, validate, repair, or answer natural-language questions over a Relate (`.rl`) property-graph database without hitting silent zero-row Cypher bugs.

## 1. MCP Integration (Recommended for Coding Agents)

Register RelateLens as a read-only MCP server pointing at your `.rl` graph:

```json
{
  "mcpServers": {
    "relatelens": {
      "command": "relatelens",
      "args": ["mcp", "/path/to/graph.rl"]
    }
  }
}
```

### Workflow with MCP Tools
1. **`schema()`**: Always call first. Returns introspected labels, typed properties, directed `(subject)-[:REL]->(object)` pairs, real high-degree example edges (resolving same-label edge direction), and which labels have duplicate `name` values.
2. **`check(cypher)`**: Validate a Cypher query *before* running it. Catches unknown labels/types/properties, reversed relationship directions, misspelled entity names (suggesting closest matches), invalid enum values, bare node returns, disconnected `MATCH` cross products, and Relate `EXPLAIN` notifications (`01N50`–`01N52`, `03N90`).
3. **`run(cypher, force=false)`**: Checks first, executes read-only if clean, and runs post-execution checks (`name_grouping_issues`, `direction_issues` on empty results, and `explain_empty` diagnostics).
4. **`explain_empty(cypher)`**: When a valid query returns `0 rows`, runs two-phase `COUNT {}` bisection across `MATCH` hops and `WHERE` predicates to report which hop or filter dropped to 0 (or whether all predicates match individually while their conjunction is `likely_empty`).
5. **`ask(question, evidence=false)`**: Full grounded Text2Cypher + repair loop with optional `evidence=true` (Personalized PageRank `r=0.5` → Prize-Collecting Steiner Tree `pcst_fast` connecting question entities to answer nodes).

## 2. CLI Reference (No MCP Required)

```bash
# Inspect live schema, example edges, and duplicate-name warnings
relatelens schema examples/nba.rl

# Pre-execution check (no LLM needed)
relatelens check examples/nba.rl "MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name"

# Diagnose why a valid query returns 0 rows (no LLM needed)
relatelens explain-empty examples/nba.rl "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) WHERE p.height_cm > 210 AND p.mass_kg < 90 RETURN p.name"

# Ask in plain English with repair loop + evidence subgraph + Mermaid export
relatelens ask examples/nba.rl "Which point guards played for the Chicago Bulls?" --evidence --mermaid evidence.mmd
```
