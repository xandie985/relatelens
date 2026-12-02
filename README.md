# RelateLens

[![CI](https://github.com/xandie985/relatelens/actions/workflows/ci.yml/badge.svg)](https://github.com/xandie985/relatelens/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

**Grounded, self-repairing Text2Cypher for [Relate](https://relatedb.ai), Neo4j's embedded graph database.**

You ask a question in plain English. RelateLens writes the Cypher, checks it against the live graph before running it, repairs it when something is off, and shows you the evidence behind the answer.

Built for the Relate by Neo4j hackathon. On 844 [CypherBench](https://github.com/megagonlabs/cypherbench) test questions with a local 27B model, it raises execution accuracy from **61.8% to 75.9%** ([results](#results)).

<!-- Before going public: add the video link and the GitHub Pages demo link here. -->

## Quickstart

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/) (or plain `pip`).

```bash
git clone https://github.com/xandie985/relatelens.git && cd relatelens
uv venv && source .venv/bin/activate && uv pip install -e ".[dev]"

# Build the example graph: CypherBench's NBA graph, 4,327 nodes and 18,991 relationships (about 1 s)
python scripts/build_example.py            # -> examples/nba.rl

# 1. See what RelateLens learns from the database (schema, example edges, duplicate names)
relatelens schema examples/nba.rl

# 2. Check a Cypher query before running it (no LLM needed)
relatelens check examples/nba.rl "MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name"
# - Direction reversed: :playsFor goes (:Player)-[:playsFor]->(:Team), not (:Team)-[:playsFor]->(:Player).
relatelens check examples/nba.rl "MATCH (p:Player {name: 'Micheal Jordan'}) RETURN p.height_cm"
# - No :Player node is named 'Micheal Jordan'. Closest existing names: ['Michael Jordan', ...]

# 2b. Diagnose why a valid query returns 0 rows (two-phase COUNT {} bisection)
relatelens explain-empty examples/nba.rl "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) WHERE p.height_cm > 210 AND p.mass_kg < 90 RETURN p.name"
# - Likely empty: pattern matches 381 row(s) and each condition matches individually [p.height_cm > 210 (50), p.mass_kg < 90 (128)], but no result satisfies all conditions together.

# 3. Ask a question, using any OpenAI-compatible endpoint (llama.cpp, Ollama, vLLM, hosted)
export RELATELENS_BASE_URL=http://localhost:8080/v1 RELATELENS_MODEL=qwen
relatelens ask examples/nba.rl "What are the names of the players the Chicago Bulls drafted in 1984?"
# MATCH (p:Player)-[d:draftedBy {year: 1984}]->(t:Team {name: 'Chicago Bulls'}) RETURN p.name   -> Michael Jordan
```

Any Relate `.rl` file works in place of `examples/nba.rl`: the schema is read from the database itself.

From Python:

```python
from relatelens import RelateLens, OpenAICompatLLM

with RelateLens("examples/nba.rl", OpenAICompatLLM(base_url="http://localhost:8080/v1", model="qwen")) as lens:
    ans = lens.ask("Which point guards have won the most awards?")
    print(ans.cypher, ans.rows, ans.attempts)   # attempts = each query tried and the issues found
```

As an MCP server for coding agents and other MCP clients (`uv pip install -e ".[mcp]"`):

```json
{"mcpServers": {"relatelens": {"command": "relatelens", "args": ["mcp", "/path/to/examples/nba.rl"]}}}
```

| Tool | What it does |
|---|---|
| `schema` | Schema plus grounding hints (example edges, non-unique names) |
| `check` | Pre-execution issues for a Cypher query, e.g. `No :Player node is named 'Micheal Jordan'. Closest existing names: ['Michael Jordan', …]` |
| `run` | Check, then execute if clean (or always, with `force`); also reports result-level problems and zero-row diagnosis |
| `explain_empty` | Two-phase `COUNT {}` bisection diagnosing which `MATCH` hop or `WHERE` filter caused a 0-row result |
| `ask` | Plain-English question → checked, repaired Cypher and its rows (`evidence=true` adds the evidence subgraph) |

All tools are read-only. See [`SKILL.md`](SKILL.md) for coding-agent setup.

Tests (offline, on a small built-in graph): `pytest`. The browser demo has its own: `cd demo && npm ci && npm test`.

## Browser demo

[`demo/`](demo/) runs RelateLens entirely in a browser tab, with no server: the NBA graph loads into
[`@relate/relate-wasm`](https://www.npmjs.com/package/@relate/relate-wasm) in about 2 s, and a JavaScript port of the
pipeline (introspection, linking, grounding hints, all pre- and post-execution checks, repair, name disambiguation)
runs in a web worker.

```bash
cd demo && python3 -m http.server 8765    # then open http://localhost:8765
```

- **Check your own Cypher** needs no model at all (includes clickable bug presets and zero-row `COUNT {}` bisection).
- **Ask** includes instant replay presets (recorded model replies verified live in `@relate/relate-wasm` with zero setup) or talks to any OpenAI-compatible endpoint that allows browser requests (CORS), such as a local llama.cpp server.

On the NBA test questions, the JavaScript checks agree with the Python ones (same verdict on all 32 model-written queries
we compared) and flag none of the 270 gold queries.

## Why

LLMs write plausible-looking Cypher that is quietly wrong. Relate often runs such queries **without any error** and returns an empty or misleading result:

- a relationship traversed in the wrong direction
- `WHERE n.height_cm > 'tall'` (string vs number) → 0 rows
- `n.name + 5` → string concatenation
- an entity name that is close but not exact (`'Future Diary'` vs `'Future Diary universe'`)
- two `MATCH` clauses that share no variable → a silent cross product
- grouping by `name` when names aren't unique → different nodes merged

RelateLens catches these by grounding every query in the actual graph, not just the schema.

## How it works

0. **Introspect.** Read the schema straight from the database (`db.schema.*` procedures plus the real relationship directions), so any Relate graph works without a hand-written schema.
1. **Link.** Find the entities and categorical values the question mentions, using the exact names stored in the graph.
2. **Ground.** Give the model the schema plus graph-derived context: real example edges for each relationship type (so direction is unambiguous) and which labels have non-unique names.
3. **Generate.** The LLM writes Cypher.
4. **Check before running.**
   - A static checker looks for unknown labels, relationship types and properties; reversed directions; names that don't exist (and suggests the closest real ones); and disconnected `MATCH` clauses.
   - Relate's `EXPLAIN` adds errors and notifications such as `01N50`–`01N52` (unknown names) and `03N90` (cross product).
5. **Run and check the result.**
   - **Direction:** if the result is empty and reversing a same-label relationship (e.g. `(:Character)-[:killedBy]->(:Character)`, where the schema can't tell you which side is which) makes the query return rows, the direction is reported. None of the 844 gold queries is flagged. Wrong directions that still return rows are left to the example-edge hints.
   - **Name grouping:** if the query groups or de-duplicates by `name` on a label where names repeat, *and* the result really contains a shared name, the merge is reported. Checking the actual result avoids false alarms: on a 100-question run, a static-only version flagged 20 correct answers, while this version flags 3.
6. **Repair.** Problems go back to the model as concrete feedback, for up to two rounds.
7. **Answer and explain.** The answer comes back with the query and the evidence. When a returned name belongs to several different nodes (the graph has 21 different "Splinter" characters), each row says which one it is, using the node's `description`. The original rows must be reproduced exactly; otherwise a note says how many nodes share the name.
8. **Show the evidence** (`relatelens ask --evidence`). This is the small subgraph that connects the question's entities to the answer:
   - **Seeds:** the linked entities plus the answer nodes.
   - **Neighbourhood:** expanded from the seeds, but hubs are not expanded through.
   - **Ranking:** Personalized PageRank (restart 0.5).
   - **Selection:** a prize-collecting Steiner tree (`pcst_fast`). Edge costs rise with hub degree, relationship types used in the answer's Cypher are cheaper, and every leaf must be a seed.

   Example: "Which fathers had children killed by Ramsay Bolton?" on a 29k-node graph, computed in 0.1 s:

   ```
   (Rickon Stark:Character)-[:hasFather]->(Eddard Stark:Character)
   (Rickon Stark:Character)-[:killedBy]->(Ramsay Bolton:Character)
   (Domeric Bolton:Character)-[:hasFather]->(Roose Bolton:Character)
   (Domeric Bolton:Character)-[:killedBy]->(Ramsay Bolton:Character)
   (Walda Frey:Character)-[:hasFather]->(Merrett Frey:Character)
   (Walda Frey:Character)-[:killedBy]->(Ramsay Bolton:Character)
   ```
   `--mermaid file.mmd` writes it as a diagram.

Everything runs locally: Relate is embedded and the LLM can be a local model (tested with Qwen3.8-27B on llama.cpp).

## Results

All numbers use the [CypherBench](https://github.com/megagonlabs/cypherbench) **test** split, domains `flight_accident`,
`nba` and `fictional_character`, with Qwen3.8-27B (Q4_K_XL GGUF, local llama.cpp, temperature 0, thinking off). A question
counts as correct if the executed result matches the gold answer (multiset of rows). The same model and settings are used
for every variant; significance is an exact McNemar test on the paired answers.

### All 844 test questions: baseline vs. RelateLens

Pipeline as of commit `2e769cf` (linking, hints, pre-execution checks, name-grouping check, up to 2 repairs).

| | Baseline | RelateLens | flight_accident | nba | fictional_character |
|---|---|---|---|---|---|
| Execution accuracy | 61.8% | **75.9%** (+14.1) | 73.0 → 85.7 | 62.6 → 81.9 | 55.8 → 67.0 |
| Lenient (extra columns allowed) | 65.3% | 79.9% | | | |

- RelateLens alone gets 148 questions right that the baseline misses; the reverse happens 29 times (p = 2·10⁻²⁰).
- Query errors dropped from 26 to 0, empty results from 106 to 50.
- Cost: 1.21 model calls and 32 s of model time per question on a local Q4 27B model (baseline: 1 call, 17 s); the prompt is about 3x longer because of the schema hints.

Records: [`eval/results/qwen27b_all844.jsonl`](eval/results/qwen27b_all844.jsonl), summary: [`qwen27b_all844_summary.json`](eval/results/qwen27b_all844_summary.json).

### What the repairs changed

124 answers went through repair and 95 of those ended correct, but "correct after repair" isn't the same as "gained by
repair". `scripts/repair_counterfactual.py` re-runs the first, pre-repair query of each one and scores it:

| Issue that triggered the repair | Repairs | Original already correct | Fixed by repair | Broken by repair | Net |
|---|---|---|---|---|---|
| Disconnected `MATCH` clauses | 52 | 35 | 5 | 0 | +5 |
| `EXPLAIN` syntax error | 12 | 0 | 7 | 0 | +7 |
| Unknown name or value | 3 | 0 | 3 | 0 | +3 |
| Unknown label, type or property | 2 | 0 | 2 | 0 | +2 |
| `EXPLAIN` cross product | 1 | 0 | 0 | 0 | 0 |
| Name grouping (result check) | 54 | 20 | 23 | 0 | **+23** |

- Pre-execution checks gain 17 questions (+2.0 points), the name-grouping check 23 (+2.7). No repair turned a correct answer wrong.
- The disconnected-`MATCH` check is the least precise: 35 of its 52 alarms were on queries that were already right, almost all
  comparisons of two named entities (`MATCH (a {name: 'X'}) MATCH (b {name: 'Y'}) RETURN a.h - b.h`). Each false alarm costs one extra model call.

### Ablation: one stage off at a time

Stratified sample of 100 of the 844 questions (seed 42), current pipeline. "Full only / arm only" counts questions that
one side answers correctly and the other doesn't.

| Variant | Accuracy | vs. full: full only / arm only | p |
|---|---|---|---|
| Baseline (no RelateLens) | 55% | 26 / 1 | < 10⁻⁶ |
| **Full pipeline** | **80%** | | |
| without graph-grounded hints | 71% | 10 / 1 | 0.012 |
| without result checks (name grouping, direction) | 74% | 6 / 0 | 0.031 |
| without entity linking | 75% | 7 / 2 | 0.18 |
| without pre-execution checks | 80% | 0 / 0 | 1.0 |

- The hints and the result-aware checks carry most of the gain. Linking helps, but on 100 questions the difference isn't significant.
- The pre-execution checks changed no answer on this sample. Their effect on the full set is about 2 points (table above),
  too small to show up in 100 questions. They are also the part that works without a model: `relatelens check`, MCP
  `check`/`run`, and the browser demo's checker, for Cypher written by people or other agents.

Records: [`eval/results/qwen27b_ablation100.jsonl`](eval/results/qwen27b_ablation100.jsonl), summary: [`qwen27b_ablation100_summary.json`](eval/results/qwen27b_ablation100_summary.json).

### Relate compatibility

All 2,286 CypherBench gold queries for these domains (plus `terrorist_attack` from the train split) execute on Relate 1.1.0,
and 2,277 match the gold answer exactly; the other 9 are ties in `ORDER BY … LIMIT 1`.

## Evaluating

`scripts/eval_cypherbench.py` runs the packaged pipeline over CypherBench questions, with arms that switch individual stages off. The benchmark data isn't shipped here: download the questions (`test.json`) and build one Relate graph per domain (`<domain>.rl`).

```bash
python scripts/eval_cypherbench.py --questions test.json --graphs graphs/ \
    --base-url http://localhost:8080/v1 --model qwen --arms baseline,full,no_hints,no_link,no_checks,no_post
```

Runs are resumable (one JSON line per question and arm in `eval/results/<tag>.jsonl`), and the summary reports execution accuracy, a lenient variant, a per-domain breakdown, and an exact McNemar test of each arm against the baseline.

## Relate capabilities used

- **Embedded Relate** through `relate-db` (Python) for the library, CLI, MCP server and evaluation harness, and
  **`@relate/relate-wasm`** for the browser demo (the graph loads into a web worker; no server).
- **Schema introspection:** `db.labels()`, `db.relationshipTypes()`, `db.schema.nodeTypeProperties()`, `db.schema.relTypeProperties()`.
- **`EXPLAIN` notifications** as pre-execution checks: unknown label, relationship type or property (`01N50`–`01N52`) and cross products (`03N90`).
- **Cypher 25** features in generated and internal queries, such as `COUNT {}` subqueries and `elementId()`.
- **MCP:** RelateLens exposes a `.rl` file to MCP clients as read-only `schema`, `check`, `run` and `ask` tools.

## Third-party tools, data and AI use

- **Libraries:** rapidfuzz, httpx, numpy, pcst_fast and the MCP Python SDK; pytest for tests.
- **Data:** CypherBench (Apache-2.0) questions and graphs, derived from Wikidata (CC0). `demo/data/nba.cypher.gz` is a Cypher export of the CypherBench NBA graph.
- **Models:** all evaluations and the demo use Qwen3.8-27B (Q4_K_XL GGUF) served locally by llama.cpp. One early 100-question comparison also used Gemini 3.5 Flash-Lite. Any OpenAI-compatible endpoint works.
- **AI-assisted development:** Claude Code (Anthropic) wrote much of the code, tests, scripts and documentation under my direction. I chose the design, reviewed the changes, and ran and checked the evaluations.

Full list with versions and licenses: [THIRD_PARTY.md](THIRD_PARTY.md).

## License

[Apache-2.0](LICENSE).
