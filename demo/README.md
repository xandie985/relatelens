# RelateLens browser demo

A static page: Relate runs as WebAssembly in a web worker, and `lens.js` is a JavaScript port of the RelateLens
pipeline (introspection, entity linking, grounding hints, checks, repair, disambiguation of shared names).

```bash
python3 -m http.server 8765     # from this folder, then open http://localhost:8765
```

- `index.html`, `style.css`, `app.js`: the page
- `worker.js`: loads `@relate/relate-wasm` 1.1.0 (from jsDelivr) and the graph, answers `ask` and `check` messages
- `lens.js`: the pipeline; `test/lens.test.mjs`: offline tests (`npm install && npm test`)
- `data/nba.cypher.gz`: the graph as a Cypher script, made with `scripts/export_cypher.py`

The language model is any OpenAI-compatible endpoint that accepts browser (CORS) requests, e.g. `llama-server`.
Settings are kept in the browser's local storage.

## Data

`data/nba.cypher.gz` is the NBA graph from [CypherBench](https://github.com/megagonlabs/cypherbench) (Apache-2.0),
which is derived from [Wikidata](https://www.wikidata.org/) (CC0).
