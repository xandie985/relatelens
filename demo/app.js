const $ = (id) => document.getElementById(id);
const worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
const pending = new Map();
let nextId = 1;

worker.onmessage = ({ data }) => {
  const p = pending.get(data.id);
  if (!p) return;
  if (data.step) return p.onStep?.(data.step);
  pending.delete(data.id);
  data.ok ? p.resolve(data.result) : p.reject(new Error(data.error));
};
const call = (msg, onStep) => new Promise((resolve, reject) => {
  const id = nextId++;
  pending.set(id, { resolve, reject, onStep });
  worker.postMessage({ id, ...msg });
});

const EXAMPLES = [
  "Which teams did Michael Jordan play for?",
  "Who coached the team whose home venue is Madison Square Garden?",
  "How many players were drafted by the Chicago Bulls?",
  "Which players named Mike James played for which teams?",
  "Which awards did Kareem Abdul-Jabbar receive?",
];

const REPLAYS = {
  "Which teams did Michael Jordan play for?": [
    "MATCH (t:Team)-[:playsFor]->(p:Player {name: 'Michael Jordon'}) RETURN t.name",
    "MATCH (p:Player {name: 'Michael Jordan'})-[:playsFor]->(t:Team) RETURN DISTINCT t.name",
  ],
  "Who coached the team whose home venue is Madison Square Garden?": [
    "MATCH (t:Team)-[:hasHomeVenue]->(v:Venue {name: 'Madison Square Garden'}) RETURN DISTINCT t.name, t.head_coach",
  ],
  "How many players were drafted by the Chicago Bulls?": [
    "MATCH (p:Player)-[:draftedBy]->(t:Team {name: 'Chicago Bulls'}) RETURN count(DISTINCT p) AS players_drafted",
  ],
  "Which players named Mike James played for which teams?": [
    "MATCH (p:Player {name: 'Mike James'})-[:playsFor]->(t:Team) RETURN p.name, count(DISTINCT t) AS teams",
    "MATCH (p:Player {name: 'Mike James'})-[:playsFor]->(t:Team) RETURN p.name, t.name ORDER BY t.name",
  ],
  "Which awards did Kareem Abdul-Jabbar receive?": [
    "MATCH (p:Player {name: 'Kareem Abdul-Jabbar'})-[:receivesAward]->(a:Award) RETURN DISTINCT a.name",
  ],
};

const CHECK_EXAMPLES = [
  ["Reversed edge + typo", "MATCH (t:Team)-[:playsFor]->(p:Player {name: 'Michael Jordon'}) RETURN t.name"],
  ["Unknown prop + bad enum", "MATCH (p:Player) WHERE p.handedness = 'ambidextrous' RETURN p.shoe_size"],
  ["Disconnected MATCH", "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) MATCH (p2:Player)-[:playsPosition]->(pos:Position) RETURN pos.name"],
  ["Bare node RETURN", "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) RETURN p"],
  ["Zero-row bisection", "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) WHERE p.height_cm > 210 AND p.mass_kg < 90 RETURN p.name"],
];

// Base URLs only: pick the model your account has. Hosted providers must allow browser (CORS) requests.
const ENDPOINT_PRESETS = [
  ["llama.cpp (local)", "http://localhost:8080/v1", "local"],
  ["Ollama (local)", "http://localhost:11434/v1", ""],
  ["OpenAI", "https://api.openai.com/v1", ""],
  ["Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", ""],
  ["OpenRouter", "https://openrouter.ai/api/v1", ""],
];
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k === "class" ? (n.className = v) : (n[k] = v);
  for (const k of kids) n.append(k);
  return n;
};
const fmt = (v) => v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);

function table(columns, rows) {
  if (!rows.length) return el("p", { class: "muted", style: "padding: 10px 12px; margin: 0" }, "No rows.");
  const t = el("table");
  t.append(el("thead", {}, el("tr", {}, ...columns.map((c) => el("th", { scope: "col" }, c)))));
  const body = el("tbody");
  for (const r of rows.slice(0, 200)) body.append(el("tr", {}, ...r.map((c) => el("td", {}, fmt(c)))));
  t.append(body);
  return t;
}
const rowsOf = (env) => (env.rows || []).map((r) => (env.columns || Object.keys(r)).map((c) => r[c]));
const issueList = (issues) => el("ul", { class: "issues" }, ...issues.map((i) => el("li", {}, i)));

// --- settings persist per browser (best effort)
const SETTINGS = ["base-url", "model"];  // never the API key
try { localStorage.removeItem("relatelens:api-key"); } catch {}  // saved by earlier versions
for (const k of SETTINGS) {
  try { const v = localStorage.getItem("relatelens:" + k); if (v) $(k).value = v; } catch {}
  $(k).addEventListener("change", () => { try { localStorage.setItem("relatelens:" + k, $(k).value); } catch {} });
}

for (const q of EXAMPLES) {
  const b = el("button", { type: "button", class: "chip", disabled: true }, q);
  b.addEventListener("click", () => { $("question").value = q; $("ask-form").requestSubmit(); });
  $("examples").append(b);
}
for (const [label, cypher] of CHECK_EXAMPLES) {
  const b = el("button", { type: "button", class: "chip", disabled: true }, label);
  b.addEventListener("click", () => { $("cypher").value = cypher; $("check-form").requestSubmit(); });
  $("check-examples").append(b);
}
for (const [label, url, mdl] of ENDPOINT_PRESETS) {
  const b = el("button", { type: "button", class: "chip", disabled: true }, label);
  b.addEventListener("click", () => {
    $("base-url").value = url;
    if (mdl) $("model").value = mdl; else { $("model").value = ""; $("model").placeholder = "model name"; $("model").focus(); }
    try { localStorage.setItem("relatelens:base-url", url); localStorage.setItem("relatelens:model", $("model").value); } catch {}
  });
  $("endpoint-presets").append(b);
}
const syncBadge = () => {
  const q = $("question").value.trim();
  const useReplay = $("replay-mode").checked && (!q || Object.hasOwn(REPLAYS, q));
  $("ask-mode-badge").textContent = useReplay ? "Replay + live WASM checks" : "Live LLM + WASM checks";
};
$("replay-mode").addEventListener("change", syncBadge);
$("question").addEventListener("input", syncBadge);

function setReady(ready) {
  for (const b of document.querySelectorAll("button")) b.disabled = !ready;
}

// --- load the graph
(async () => {
  try {
    const info = await call({ type: "load", dataUrl: new URL("./data/nba.cypher.gz", location.href).href });
    $("status").textContent = `Graph ready: ${info.nodes.toLocaleString()} nodes, ${info.rels.toLocaleString()} relationships `
      + `(loaded in ${(info.loadMs / 1000).toFixed(1)} s, schema read in ${info.contextMs} ms).`;
    $("status").className = "status ready";
    $("schema").textContent = info.schema + "\n\n" + info.hints;
    setReady(true);
  } catch (e) {
    $("status").textContent = "Could not load the graph: " + e.message;
    $("status").className = "status error";
  }
})();

// --- ask
$("ask-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const question = $("question").value.trim();
  if (!question) return;
  setReady(false);
  $("trace").hidden = false; $("answer").hidden = true;
  const steps = $("steps"); steps.replaceChildren();
  let n = 0;
  const busy = el("li", { class: "busy" }, el("div", { class: "label" }, "Writing Cypher…"));
  const onStep = (s) => {
    busy.remove();
    if (s.type === "linked") {
      const names = s.entities.map(([name, label]) => `${name} (${label})`).join(", ") || "none";
      steps.append(el("li", { class: "ok" }, el("div", { class: "label" }, "Linked entities"), el("div", { class: "small" }, names)));
    } else if (s.type === "attempt") {
      n++;
      const ok = !s.issues.length;
      const li = el("li", { class: ok ? "ok" : "bad" },
        el("div", { class: "label" }, n === 1 ? "First query" : `Repair ${n - 1}`,
          el("span", { class: "pill " + (ok ? "ok" : "warn") }, ok ? "passed checks" : `${s.issues.length} issue${s.issues.length > 1 ? "s" : ""}`)),
        el("pre", { class: "code" }, s.cypher));
      if (!ok) li.append(issueList(s.issues));
      steps.append(li);
      if (!ok) { busy.firstChild.textContent = "Repairing…"; }
    }
    if (!(s.type === "attempt" && !s.issues.length)) steps.append(busy);
  };
  try {
    const llm = { baseUrl: $("base-url").value.trim(), model: $("model").value.trim(), apiKey: $("api-key").value || undefined };
    const replayReplies = $("replay-mode").checked && Object.hasOwn(REPLAYS, question) ? REPLAYS[question] : undefined;
    const a = await call({ type: "ask", question, llm, replayReplies, hints: $("hints").checked }, onStep);
    busy.remove();
    $("answer").hidden = false;
    const label = { ok: ["ok", "answered"], empty: ["warn", "no rows"], error: ["bad", "error"] }[a.status];
    $("answer-meta").replaceChildren(`${a.rows.length} row${a.rows.length === 1 ? "" : "s"}, ${a.replayed ? "replayed LLM + live WASM" : `${a.llmCalls} model call${a.llmCalls > 1 ? "s" : ""}, ${a.llmSeconds} s`}`,
      el("span", { class: "pill " + label[0] }, label[1]),
      ...(a.attempts.length > 1 ? [el("span", { class: "pill ok" }, "repaired")] : []));
    $("answer-cypher").textContent = a.cypher;
    let cols = a.columns, rows = a.rows;
    if (a.rowDetails) {  // shared names: add each node's description next to the name column
      const idx = [...new Set(a.rowDetails.flatMap((d) => Object.keys(d).map(Number)))].sort((x, y) => x - y);
      cols = cols.flatMap((c, i) => idx.includes(i) ? [c, "about"] : [c]);
      rows = rows.map((r, k) => r.flatMap((c, i) => idx.includes(i) ? [c, a.rowDetails[k][i] ?? ""] : [c]));
    }
    $("answer-table").replaceChildren(a.error ? el("div", { class: "error-box" }, a.error) : table(cols, rows),
      ...(a.notes || []).map((t) => el("p", { class: "muted small", style: "padding: 6px 12px; margin: 0" }, t)));
  } catch (e) {
    busy.remove();
    steps.append(el("li", { class: "bad" }, el("div", { class: "error-box" },
      `${e.message}. Is the model endpoint running and does it allow browser (CORS) requests?`)));
  } finally {
    setReady(true);
  }
});

// --- check
$("check-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  setReady(false);
  const out = $("check-out");
  try {
    const { issues, result, emptyNotes } = await call({ type: "check", cypher: $("cypher").value });
    const kids = [];
    if (issues.length) {
      kids.push(el("p", {}, el("span", { class: "pill warn", style: "margin-left:0" }, `${issues.length} issue${issues.length > 1 ? "s" : ""}`), " found before running. Not executed."), issueList(issues));
    } else if (result?.error) {
      kids.push(el("div", { class: "error-box" }, result.error));
    } else {
      kids.push(el("p", {}, el("span", { class: "pill ok", style: "margin-left:0" }, "passed checks"), ` ${result.rows.length} row${result.rows.length === 1 ? "" : "s"}.`),
        el("div", { class: "table-wrap" }, table(result.columns, rowsOf(result))));
      if (emptyNotes?.length) kids.push(issueList(emptyNotes));
    }
    out.replaceChildren(...kids);
  } catch (e) {
    out.replaceChildren(el("div", { class: "error-box" }, e.message));
  } finally {
    setReady(true);
  }
});
