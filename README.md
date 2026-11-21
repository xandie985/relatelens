# RelateLens

**Grounded, self-repairing Text2Cypher for [Relate](https://neo4j.com/), Neo4j's embedded graph database.**

You ask a question in plain English. RelateLens writes the Cypher, checks it against the live graph before running it, repairs it when something is off, and shows you the evidence behind the answer.

> Status: **in development** for the Relate by Neo4j hackathon (submission due 11 Dec 2026). The feasibility tests passed (see [Results so far](#results-so-far)), and the core pipeline is available here as the `relatelens` Python package and CLI.

## Quickstart

```bash
uv venv && uv pip install -e ".[dev]"

# 1. See what RelateLens learns from your database (schema, example edges, duplicate names)
relatelens schema my_graph.rl

# 2. Check a Cypher query before running it (no LLM needed)
relatelens check my_graph.rl "MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name"
# - Direction reversed: :playsFor goes (:Player)-[:playsFor]->(:Team), not (:Team)-[:playsFor]->(:Player).

# 3. Ask a question, using any OpenAI-compatible endpoint (llama.cpp, Ollama, vLLM, hosted)
export RELATELENS_BASE_URL=http://localhost:8080/v1 RELATELENS_MODEL=qwen
relatelens ask my_graph.rl "Which point guards have won the most awards?"
```

From Python:

```python
from relatelens import RelateLens, OpenAICompatLLM

with RelateLens("my_graph.rl", OpenAICompatLLM(base_url="http://localhost:8080/v1", model="qwen")) as lens:
    ans = lens.ask("Who were the teachers of Raphael?")
    print(ans.cypher, ans.rows, ans.attempts)   # attempts = each query tried and the issues found
```

As an MCP server for coding agents and other MCP clients (`uv pip install -e ".[mcp]"`):

```json
{"mcpServers": {"relatelens": {"command": "relatelens", "args": ["mcp", "/path/to/my_graph.rl"]}}}
```

| Tool | What it does |
|---|---|
| `schema` | Schema plus grounding hints (example edges, non-unique names) |
| `check` | Pre-execution issues for a Cypher query, e.g. `No :Player node is named 'Micheal Jordan'. Closest existing names: ['Michael Jordan', …]` |
| `run` | Check, then execute if clean (or always, with `force`); also reports result-level problems |
| `ask` | Plain-English question → checked, repaired Cypher and its rows |

All tools are read-only.

Run the tests (offline, on a small built-in graph): `pytest`.

## Browser demo

[`demo/`](demo/) runs RelateLens entirely in a browser tab: the NBA graph (4,327 nodes, 18,991 relationships) loads into
[`@relate/relate-wasm`](https://www.npmjs.com/package/@relate/relate-wasm) in about 2 s, and a JavaScript port of the
pipeline (introspection, linking, grounding hints, all pre- and post-execution checks, repair, name disambiguation)
runs in a web worker. It talks to any OpenAI-compatible endpoint that allows browser requests, such as a local llama.cpp server.

```bash
cd demo && python3 -m http.server 8765    # then open http://localhost:8765
```

The "Check your own Cypher" box needs no model at all. On the NBA test questions, the JavaScript checks agree with the
Python ones (same verdict on all 32 model-written queries we compared) and flag none of the 270 gold queries.
`npm install && npm test` in `demo/` runs its offline tests against the WASM build.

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
5. **Run and check the result.** If the result is empty and reversing a same-label relationship (e.g. `(:Character)-[:killedBy]->(:Character)`, where the schema can't tell you which side is which) makes the query return rows, the direction is reported. On the Qwen 100-question run this flagged 3 wrong baseline answers and 1 wrong K4b answer, with no correct answers and none of the 844 gold queries flagged. Wrong directions that still return rows are left to the example-edge hints. Also, if the query groups or de-duplicates by `name` on a label where names repeat, *and* the result really contains a shared name, the merge is reported. Checking the actual result avoids false alarms: on the Qwen run, a static-only version flagged 20 correct answers, while this version flags 3.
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

## Results so far

Paired test on 100 questions sampled from the [CypherBench](https://github.com/megagonlabs/cypherbench) **test** split (domains `flight_accident`, `nba`, `fictional_character`). The same model, prompts and temperature 0 were used for every variant. A question counts as correct if the executed result matches the gold answer.

| Model | Zero-shot baseline | + linking & checks | + graph-grounded hints |
|---|---|---|---|
| Qwen3.8-27B (Q4, local, llama.cpp) | 57% | **68%** (+11, p = 0.007) | **77%** (+20, p = 0.0001) |
| Gemini 3.5 Flash-Lite | 67% | 72% (+5, n.s.) | — |

Full test split for these three domains (all 844 questions), same model, baseline vs. the complete pipeline
(pipeline as of commit `2e769cf`: linking, hints, pre-execution checks, name-grouping check, up to 2 repairs):

| | Baseline | RelateLens | flight_accident | nba | fictional_character |
|---|---|---|---|---|---|
| Execution accuracy | 61.8% | **75.9%** (+14.1) | 73.0 → 85.7 | 62.6 → 81.9 | 55.8 → 67.0 |
| Lenient (extra columns allowed) | 65.3% | 79.9% | | | |

- RelateLens alone gets 148 questions right that the baseline misses; the reverse happens 29 times (exact McNemar p ≈ 2·10⁻²⁰).
- 124 answers went through repair; 95 of those ended correct. Query errors dropped from 26 to 0, empty results from 106 to 50.
- Cost: 1.21 model calls and 32 s of model time per question on a local Q4 27B model (baseline: 1 call, 17 s); the prompt is about 3x longer because of the schema hints.

Records: `eval/results/qwen27b_all844.jsonl`, summary: `eval/results/qwen27b_all844_summary.json`.

Ablation on a stratified sample of 100 of those questions (seed 42), current pipeline, one stage switched off at a time.
"Full only / arm only" counts questions that one side answers correctly and the other doesn't:

| Variant | Accuracy | vs. full: full only / arm only | p (exact McNemar) |
|---|---|---|---|
| Baseline (no RelateLens) | 55% | 26 / 1 | < 10⁻⁶ |
| **Full pipeline** | **80%** | | |
| without graph-grounded hints | 71% | 10 / 1 | 0.012 |
| without result checks (name grouping, direction) | 74% | 6 / 0 | 0.031 |
| without entity linking | 75% | 7 / 2 | 0.18 |
| without pre-execution checks | 80% | 0 / 0 | 1.0 |

- The hints and the result-aware checks carry the gain. Linking helps, but on 100 questions the difference isn't significant.
- The pre-execution checks changed no answer on this sample: with hints in the prompt, the model rarely writes a wrong label,
  direction or name, and an empty result still triggers the result checks. They remain useful as a standalone tool
  (`relatelens check`, MCP `check`/`run`, the browser demo) for Cypher written by people or other agents.

Records: `eval/results/qwen27b_ablation100.jsonl`, summary: `eval/results/qwen27b_ablation100_summary.json`.

Relate compatibility, checked by running all 2,286 CypherBench gold queries for these domains (plus `terrorist_attack` from the train split) on Relate 1.1.0:
- **All 2,286 execute.**
- **2,277 match the gold answer exactly.** The other 9 are ties in `ORDER BY … LIMIT 1`.

## Evaluating

`scripts/eval_cypherbench.py` runs the packaged pipeline over [CypherBench](https://github.com/megagonlabs/cypherbench) questions, with arms that switch individual stages off. The benchmark data isn't shipped here: download the questions (`test.json`) and build one Relate graph per domain (`<domain>.rl`).

```bash
python scripts/eval_cypherbench.py --questions test.json --graphs graphs/ \
    --base-url http://localhost:8080/v1 --model qwen --arms baseline,full,no_hints,no_link,no_checks,no_post
```

Runs are resumable (one JSON line per question and arm in `eval/results/<tag>.jsonl`), and the summary reports execution accuracy, a lenient variant, a per-domain breakdown, and an exact McNemar test of each arm against the baseline.

## Stack

- **Database:** Relate 1.1.x (`relate-db` for Python, `@relate/relate-wasm` for the browser), Cypher 25
- **LLM:** any OpenAI-compatible endpoint, either local (llama.cpp / Ollama) or hosted
- **Retrieval:** `fastembed` (`bge-small-en-v1.5`); `pcst_fast` for evidence subgraphs
- **Benchmark:** CypherBench (Apache-2.0)

## Roadmap

- [x] Feasibility tests: loading, gold-query compatibility, EXPLAIN diagnostics, browser (WASM) load and vector search, paired LLM test
- [x] Package the pipeline (introspect → link → ground → check → run → repair) as a library and CLI
- [x] Data-aware check for name-vs-node grouping
- [x] MCP server (`schema`, `check`, `run`, `ask`)
- [x] Disambiguate repeated names in answers (four "Splinter" rows → which Splinter each one is, from the node's `description`)
- [x] Data-aware check for same-label direction (on empty results)
- [x] Evidence view (PPR → PCST subgraph; `ask --evidence`, `--mermaid`, MCP `ask(evidence=true)`)
- [x] Browser demo on `@relate/relate-wasm` (`demo/`)
- [x] Full evaluation on all 844 test questions, with per-check ablation

## License

TBD
