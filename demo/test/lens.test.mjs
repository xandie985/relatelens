import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import * as L from "../lens.js";

const pkgDir = new URL("../node_modules/@relate/relate-wasm/", import.meta.url).pathname;
const { initSync, RelateDb } = await import(pkgDir + "relate.js");
initSync({ module: fs.readFileSync(pkgDir + "relate_bg.wasm") });

const FIXTURE = `CREATE (bulls:Team {name: 'Chicago Bulls'}), (knicks:Team {name: 'New York Knicks'}),
  (pg:Position {name: 'point guard'}), (sg:Position {name: 'shooting guard'}),
  (mj:Player {name: 'Michael Jordan', handedness: 'right'}), (sp:Player {name: 'Scottie Pippen', handedness: 'right'}),
  (mj1:Player {name: 'Mike James', handedness: 'right'}), (mj2:Player {name: 'Mike James', handedness: 'left'}),
  (mj)-[:playsFor {start_year: 1984}]->(bulls), (sp)-[:playsFor {start_year: 1987}]->(bulls),
  (mj1)-[:playsFor {start_year: 2003}]->(bulls), (mj2)-[:playsFor {start_year: 2017}]->(knicks),
  (mj)-[:playsPosition]->(sg), (sp)-[:playsPosition]->(sg), (mj1)-[:playsPosition]->(pg), (mj2)-[:playsPosition]->(pg),
  (splinter:Character {name: 'Splinter'}), (raph:Character {name: 'Raphael'}), (shredder:Character {name: 'Shredder'}),
  (splinter)-[:hasStudent]->(raph), (shredder)-[:killedBy]->(splinter);`;

const db = new RelateDb();
db.executeScript(FIXTURE, null);
const exec = (q, params) => JSON.parse(db.execute(q, params ? JSON.stringify(params) : null));
const ctx = L.buildContext(exec);
const scripted = (...replies) => { const prompts = []; const f = async (p) => { prompts.push(p); return replies.shift(); }; f.prompts = prompts; return f; };

test("introspection", () => {
  assert.deepEqual(Object.keys(ctx.nodeProps).sort(), ["Character", "Player", "Position", "Team"]);
  assert.deepEqual(ctx.relPairs.playsFor, [["Player", "Team"]]);
  assert.equal(ctx.relProps.playsFor.start_year, "int");
  assert.deepEqual(ctx.dupNames, { Player: [1, 2] });
  assert.deepEqual(ctx.enums["Player.handedness"], ["left", "right"]);
  assert.match(L.hintsText(ctx), /Splinter hasStudent Raphael/);
});

test("linking", () => {
  const l = L.link("Which players played for the Chicago Bulls as a point guard?", ctx);
  assert.deepEqual(l.entities, [["Chicago Bulls", "Team"], ["point guard", "Position"]]);
  const f = L.link("How tall is Micheal Jordan on the Chicago Bull?", ctx);
  assert.deepEqual(f.entities, [["Michael Jordan", "Player"], ["Chicago Bulls", "Team"]]);
  const dBig = new RelateDb();
  dBig.executeScript(
    "CREATE (:Character {name: 'Raphael'}), " + Array.from({ length: 60 }, (_, i) => `(:Character {name: 'Char${i}'})`).join(", ") + ";",
    null
  );
  const cBig = L.buildContext((q) => JSON.parse(dBig.execute(q, null)));
  const p = L.link("Which characters were created by Raphael Sanzio?", cBig);
  assert.deepEqual(p.entities, []);
});

test("checks match the Python checker", () => {
  assert.deepEqual(L.staticIssues("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name, t.name", ctx), []);
  assert.match(L.schemaIssues("MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p.name", ctx)[0], /Direction reversed/);
  assert.match(L.schemaIssues("MATCH (p:Player) RETURN p.shoe_size", ctx)[0], /Property shoe_size/);
  assert.match(L.schemaIssues("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p", ctx)[0], /whole node p/);
  assert.match(L.roleDirectionIssues("MATCH (killer:Character)-[:killedBy]->(victim:Character) RETURN killer.name", ctx)[0], /Role\/direction contradiction/);
  assert.equal(L.roleDirectionIssues("MATCH (victim:Character)-[:killedBy]->(killer:Character) RETURN killer.name", ctx).length, 0);
  assert.match(L.pinnedCountIssues("MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) WITH p, count(DISTINCT t) AS n RETURN p.name, n", ctx)[0], /always 1/);
  const bulls = "MATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) ";
  for (const ok of [bulls + "RETURN count(t)", bulls + "RETURN t.name, count(t) AS players",
    "MATCH (p:Player)-[:playsFor]->(t:Team) WHERE t.name = 'Chicago Bulls' RETURN count(t)"]) assert.deepEqual(L.pinnedCountIssues(ok, ctx), [], ok);
  for (const bad of [bulls + "RETURN count(DISTINCT t)", bulls + "RETURN p.name, count(t) AS n"]) assert.equal(L.pinnedCountIssues(bad, ctx).length, 1, bad);
  assert.match(L.valueIssues("MATCH (t:Team {name: 'Chicago Bull'}) RETURN t", ctx)[0], /"Chicago Bulls"/);
  assert.equal(L.crossMatchIssues("MATCH (:Player)-[:playsFor]->(t:Team) MATCH (:Player)-[:playsPosition]->(p:Position) RETURN p").length, 1);
  assert.equal(L.crossMatchIssues("MATCH (a:Player {name: 'Michael Jordan'}) MATCH (b:Player {name: 'Scottie Pippen'}) RETURN a.name, b.name").length, 0);
  assert.match(L.explainIssues(exec("EXPLAIN MATCH (n:Baller) RETURN n"))[0], /01N50/);
  const q = "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) RETURN p.name, count(*) AS n";
  assert.equal(L.nameGroupingIssues(q, [["Mike James", 2]], ctx).length, 1);
  assert.equal(L.nameGroupingIssues(q, [["Michael Jordan", 1]], ctx).length, 0);
  const wrong = "MATCH (:Character {name: 'Splinter'})<-[:hasStudent]-(s:Character) RETURN s.name";
  assert.match(L.directionIssues(wrong, [], ctx, exec)[0], /reversed it returns 1/);
  const emptyNotes = L.explainEmpty("MATCH (p:Player)-[:playsFor]->(t:Team) WHERE p.handedness = 'left' AND t.name = 'Chicago Bulls' RETURN p.name", ctx, exec);
  assert.match(emptyNotes[0] || "", /Likely empty:/);
  const topoNotes = L.explainEmpty("MATCH (p:Player {name: 'Michael Jordan'})-[:playsFor]->(t:Team)-[:playsPosition]->(pos:Position) RETURN pos.name", ctx, exec);
  assert.match(topoNotes[0] || "", /Empty at hop 2/);
});

test("ask repairs a wrong name and direction", async () => {
  const llm = scripted("MATCH (t:Team {name: 'Bulls'})-[:playsFor]->(p:Player) RETURN p.name",
                       "```cypher\nMATCH (p:Player)-[:playsFor]->(t:Team {name: 'Chicago Bulls'}) RETURN p.name\n```");
  const ans = await L.ask("Who played for the Bulls?", ctx, exec, llm);
  assert.equal(ans.status, "ok");
  assert.equal(ans.attempts.length, 2);
  assert.match(ans.attempts[0].issues.join(" "), /Direction reversed.*Chicago Bulls/s);
  assert.equal(ans.rows.length, 3);
  assert.match(llm.prompts[0], /Splinter hasStudent Raphael/);
});

test("extractCypher handles paired and unpaired code fences", () => {
  assert.equal(L.extractCypher("```cypher\nMATCH (n) RETURN n;\n```"), "MATCH (n) RETURN n");
  assert.equal(L.extractCypher("MATCH (n) RETURN n.name\n```"), "MATCH (n) RETURN n.name");
  assert.equal(L.extractCypher("MATCH (n) RETURN n\n```\nThis returns all nodes."), "MATCH (n) RETURN n");
  assert.equal(L.extractCypher("```cypher\nMATCH (n) RETURN n;"), "MATCH (n) RETURN n");
  assert.equal(L.extractCypher("Here it is:\n```cql\nMATCH (n) RETURN n\n```\nDone."), "MATCH (n) RETURN n");
});

test("repeated rows are de-duplicated by node, shared names kept apart", async () => {
  const q = "MATCH (p:Player)-[:playsPosition]->(pos:Position) RETURN pos.name";
  const ans = await L.ask("Which positions do players play?", ctx, exec, scripted(q));
  assert.deepEqual(ans.rows.map((r) => r[0]).sort(), ["point guard", "shooting guard"]);
  assert.match(ans.cypher, /WITH DISTINCT pos/);
  assert.equal(ans.attempts[0].cypher, q);
  assert.match(ans.notes[0], /Removed 2 repeated row/);
  const rows4 = [["point guard"], ["point guard"], ["shooting guard"], ["shooting guard"]];
  assert.equal(L.dedupeRewrite(q.replace("RETURN", "RETURN DISTINCT"), rows4, ctx), null);
  assert.equal(L.dedupeRewrite(q + ", count(p) AS n", rows4, ctx), null);
  assert.equal(L.dedupeRewrite("MATCH (p:Player)-[r:playsFor]->(t:Team) RETURN t.name, r.start_year", rows4, ctx), null);
  const shared = "MATCH (p:Player {name: 'Mike James'})-[:playsPosition]->(:Position) RETURN p.name";
  const a2 = await L.ask("Which players named Mike James play a position?", ctx, exec, scripted(shared));
  assert.equal(a2.rows.length, 2);
  assert.equal(a2.cypher, shared);
});

test("shared names get descriptions", () => {
  const d2 = new RelateDb();
  d2.executeScript(`CREATE (a:Player {name: 'Mike James', description: 'born 1975'}), (b:Player {name: 'Mike James', description: 'born 1990'}),
    (t:Team {name: 'Bulls'}), (u:Team {name: 'Knicks'}), (a)-[:playsFor]->(t), (b)-[:playsFor]->(u);`, null);
  const ex = (q) => JSON.parse(d2.execute(q, null));
  const c = L.buildContext(ex);
  const q = "MATCH (p:Player {name: 'Mike James'})-[:playsFor]->(t:Team) RETURN p.name, t.name ORDER BY t.name";
  const rows = ex(q).rows.map((r) => Object.values(r));
  const { details, notes } = L.disambiguate(q, rows, c, ex);
  assert.deepEqual(notes, []);
  assert.deepEqual(details, [{ 0: "born 1975" }, { 0: "born 1990" }]);
});

test("LLM client adapts to strict hosted APIs", async () => {
  const bodies = [];
  const strict = (reject) => async (_url, init) => {
    const body = JSON.parse(init.body); bodies.push(body);
    const bad = Object.keys(body).find((k) => reject.includes(k));
    if (bad) return { ok: false, status: 400, text: async () => `Unrecognized request argument supplied: ${bad}` };
    return { ok: true, json: async () => ({ choices: [{ message: { content: "MATCH (n) RETURN n" } }] }) };
  };
  const hosted = L.openAICompat({ baseUrl: "https://api.openai.com/v1", model: "m", apiKey: "k", fetchFn: strict(["chat_template_kwargs"]) });
  assert.equal(await hosted("q"), "MATCH (n) RETURN n");
  assert.equal(bodies.length, 1);
  assert.ok(!("chat_template_kwargs" in bodies[0]));

  bodies.length = 0;
  const local = L.openAICompat({ baseUrl: "http://localhost:8080/v1", model: "m", fetchFn: strict(["chat_template_kwargs", "max_tokens", "temperature"]) });
  assert.equal(await local("q"), "MATCH (n) RETURN n");
  const last = bodies.at(-1);
  assert.ok(!("chat_template_kwargs" in last) && !("temperature" in last) && last.max_completion_tokens === 4096);
  const n = bodies.length;
  await local("again");
  assert.equal(bodies.length, n + 1);
});
