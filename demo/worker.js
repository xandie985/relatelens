// Module worker: owns the in-browser Relate database (@relate/relate-wasm) and runs RelateLens against it,
// so the page never blocks while the graph loads or a query runs.
import * as L from "./lens.js";

const WASM = "https://cdn.jsdelivr.net/npm/@relate/relate-wasm@1.5.0/relate.js";
let db, ctx, exec;

async function load(dataUrl) {
  const t0 = performance.now();
  const { default: init, RelateDb } = await import(WASM);
  await init();
  const res = await fetch(dataUrl);
  if (!res.ok) throw new Error(`Could not fetch ${dataUrl}: ${res.status}`);
  const script = await new Response(res.body.pipeThrough(new DecompressionStream("gzip"))).text();
  db = new RelateDb();
  const errors = db.executeScript(script, null).map((e) => JSON.parse(e).error).filter(Boolean);
  if (errors.length) throw new Error(`Graph script failed: ${errors[0]}`);
  exec = (q, params) => JSON.parse(db.execute(q, params ? JSON.stringify(params) : null));
  const loadMs = performance.now() - t0;
  const t1 = performance.now();
  ctx = L.buildContext(exec);
  const counts = exec("MATCH (n) WITH count(n) AS nodes MATCH ()-[r]->() RETURN nodes, count(r) AS rels").rows[0];
  return { ...counts, loadMs: Math.round(loadMs), contextMs: Math.round(performance.now() - t1),
    schema: L.schemaText(ctx), hints: L.hintsText(ctx) };
}

self.onmessage = async ({ data: msg }) => {
  const reply = (body) => self.postMessage({ id: msg.id, ...body });
  try {
    if (msg.type === "load") return reply({ ok: true, result: await load(msg.dataUrl) });
    if (!ctx) throw new Error("The graph is still loading.");
    if (msg.type === "check") {
      const issues = L.checkQuery(msg.cypher, ctx, exec);
      const result = issues.length && !msg.force ? null : exec(msg.cypher);
      const emptyNotes = result && !result.error && !(result.rows?.length) ? L.explainEmpty(msg.cypher, ctx, exec) : [];
      return reply({ ok: true, result: { issues, result, emptyNotes } });
    }
    if (msg.type === "ask") {
      let complete;
      if (Array.isArray(msg.replayReplies) && msg.replayReplies.length) {
        const queue = [...msg.replayReplies];
        complete = async () => queue.shift() ?? "";
      } else {
        complete = L.openAICompat(msg.llm);
      }
      const answer = await L.ask(msg.question, ctx, exec, complete, {
        hints: msg.hints !== false, onStep: (step) => self.postMessage({ id: msg.id, step }),
      });
      if (Array.isArray(msg.replayReplies)) answer.replayed = true;
      return reply({ ok: true, result: answer });
    }
    throw new Error(`Unknown message ${msg.type}`);
  } catch (e) {
    reply({ ok: false, error: String(e?.message || e) });
  }
};
