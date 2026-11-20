# RelateLens

**Grounded, self-repairing Text2Cypher for [Relate](https://neo4j.com/), Neo4j's embedded graph database.**

You ask a question in plain English. RelateLens writes the Cypher, checks it against the live graph before running it, repairs it when something is off, and shows you the evidence behind the answer.

> Status: **in development** for the Relate by Neo4j hackathon (submission due 11 Dec 2026). The feasibility tests are done and passed (see [Results so far](#results-so-far)); the product code is being built in this repository.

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

1. **Link.** Find the entities and categorical values the question mentions, using the exact names stored in the graph.
2. **Ground.** Give the model the schema plus graph-derived context: real example edges for each relationship type (so direction is unambiguous) and which labels have non-unique names.
3. **Generate.** The LLM writes Cypher.
4. **Check before running.**
   - A static checker looks for unknown labels, relationship types and properties; reversed directions; names that don't exist (and suggests the closest real ones); and disconnected `MATCH` clauses.
   - Relate's `EXPLAIN` adds errors and notifications such as `01N50`–`01N52` (unknown names) and `03N90` (cross product).
5. **Repair.** Problems go back to the model as concrete feedback, for up to two rounds.
6. **Run and explain.** The query is executed and the answer comes back with the query and the evidence. Planned: a Personalized-PageRank → prize-collecting Steiner tree subgraph for the "show me why" view.

Everything runs locally: Relate is embedded and the LLM can be a local model (tested with Qwen3.8-27B on llama.cpp).

## Results so far

Paired test on 100 questions sampled from the [CypherBench](https://github.com/megagonlabs/cypherbench) **test** split (domains `flight_accident`, `nba`, `fictional_character`). The same model, prompts and temperature 0 were used for every variant. A question counts as correct if the executed result matches the gold answer.

| Model | Zero-shot baseline | + linking & checks | + graph-grounded hints |
|---|---|---|---|
| Qwen3.8-27B (Q4, local, llama.cpp) | 57% | **68%** (+11, p = 0.007) | **77%** (+20, p = 0.0001) |
| Gemini 3.5 Flash-Lite | 67% | 72% (+5, n.s.) | — |

Relate compatibility, checked by running all 2,286 CypherBench gold queries for these domains (plus `terrorist_attack` from the train split) on Relate 1.1.0:
- **All 2,286 execute.**
- **2,277 match the gold answer exactly.** The other 9 are ties in `ORDER BY … LIMIT 1`.

## Stack

- **Database:** Relate 1.1.x (`relate-db` for Python, `@relate/relate-wasm` for the browser), Cypher 25
- **LLM:** any OpenAI-compatible endpoint, either local (llama.cpp / Ollama) or hosted
- **Retrieval:** `fastembed` (`bge-small-en-v1.5`); `pcst_fast` for evidence subgraphs
- **Benchmark:** CypherBench (Apache-2.0)

## Roadmap

- [x] Feasibility tests: loading, gold-query compatibility, EXPLAIN diagnostics, browser (WASM) load and vector search, paired LLM test
- [ ] Package the pipeline (link → ground → check → repair → run) as a library and an MCP server
- [ ] Deterministic checks for name-vs-node grouping and same-label direction
- [ ] Evidence view (PPR → PCST subgraph)
- [ ] Browser demo on `@relate/relate-wasm`
- [ ] Full evaluation on all 844 test questions, with per-check ablation

## License

TBD
