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
});

test("checks match the Python checker", () => {
  assert.deepEqual(L.staticIssues("MATCH (p:Player)-[:playsFor]->(t:Team) RETURN p.name, t.name", ctx), []);
  assert.match(L.schemaIssues("MATCH (t:Team)-[:playsFor]->(p:Player) RETURN p", ctx)[0], /Direction reversed/);
  assert.match(L.schemaIssues("MATCH (p:Player) RETURN p.shoe_size", ctx)[0], /Property shoe_size/);
  assert.match(L.valueIssues("MATCH (t:Team {name: 'Chicago Bull'}) RETURN t", ctx)[0], /"Chicago Bulls"/);
  assert.equal(L.crossMatchIssues("MATCH (:Player)-[:playsFor]->(t:Team) MATCH (:Player)-[:playsPosition]->(p:Position) RETURN p").length, 1);
  assert.match(L.explainIssues(exec("EXPLAIN MATCH (n:Baller) RETURN n"))[0], /01N50/);
  const q = "MATCH (p:Player)-[:playsPosition]->(:Position {name: 'point guard'}) RETURN p.name, count(*) AS n";
  assert.equal(L.nameGroupingIssues(q, [["Mike James", 2]], ctx).length, 1);
  assert.equal(L.nameGroupingIssues(q, [["Michael Jordan", 1]], ctx).length, 0);
  const wrong = "MATCH (:Character {name: 'Splinter'})<-[:hasStudent]-(s:Character) RETURN s.name";
  assert.match(L.directionIssues(wrong, [], ctx, exec)[0], /reversed it returns 1/);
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
