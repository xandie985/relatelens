# Third-party software, data and models

RelateLens is licensed under Apache-2.0 (see [LICENSE](LICENSE)). It depends on, or was evaluated with, the following.
Nothing below is vendored into this repository except the example/demo graphs noted under Data.

## Runtime dependencies (Python)

| Package | Used for | License |
|---|---|---|
| [relate-db](https://github.com/relatedb/relate) | Embedded Relate database: schema introspection, `EXPLAIN`, query execution | Apache-2.0 |
| [httpx](https://github.com/encode/httpx) | Calls to OpenAI-compatible chat endpoints | BSD-3-Clause |
| [rapidfuzz](https://github.com/rapidfuzz/RapidFuzz) | Fuzzy entity linking and closest-name suggestions | MIT |
| [mcp](https://github.com/modelcontextprotocol/python-sdk) (optional, `[mcp]`) | MCP server | MIT |
| [numpy](https://numpy.org) (optional, `[evidence]`) | Personalized PageRank | BSD-3-Clause (and bundled permissive licenses) |
| [pcst_fast](https://github.com/fraenkel-lab/pcst_fast) (optional, `[evidence]`) | Prize-collecting Steiner tree for the evidence view | MIT (its LICENSE file; the PyPI metadata field says GPL). Its 1.0.10 Linux wheels give wrong results with NumPy 2, so the extras pin NumPy < 2 on Linux and RelateLens checks it on first use. |
| [pytest](https://pytest.org) (dev) | Tests | MIT |

## Browser demo

| Package | Used for | License |
|---|---|---|
| [@relate/relate-wasm](https://www.npmjs.com/package/@relate/relate-wasm) 1.5.0 | Relate compiled to WebAssembly, loaded from jsDelivr at runtime | Apache-2.0 |

## Data

| Data | Used for | License |
|---|---|---|
| [CypherBench](https://github.com/megagonlabs/cypherbench) | Evaluation questions, gold queries and graphs (not shipped here, except as below) | Apache-2.0 |
| `demo/data/nba.cypher.gz` | The CypherBench NBA graph exported as a Cypher script (shipped) | Apache-2.0 (CypherBench), derived from Wikidata |
| `examples/nba.rl`, `examples/flight_accident.rl` | The CypherBench NBA and flight-accident graphs as Relate single-file stores (shipped) | Apache-2.0 (CypherBench), derived from Wikidata |
| [Wikidata](https://www.wikidata.org) | Source of the CypherBench graphs | CC0-1.0 |

`eval/results/*.jsonl` contain CypherBench question text and the queries our pipeline generated for them.

## Models

| Model | Used for |
|---|---|
| Qwen3.8-27B, `unsloth/Qwen3.8-27B-GGUF` (Q4_K_XL), served locally with [llama.cpp](https://github.com/ggml-org/llama.cpp) | All reported evaluations and the demo. See the model card for its license. |
| Gemini 3.5 Flash-Lite (Google, hosted) | One early 100-question feasibility comparison |

RelateLens does not ship model weights; it talks to any OpenAI-compatible endpoint you configure.
