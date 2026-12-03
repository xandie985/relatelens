// RelateLens core, ported to JavaScript for the browser (mirrors relatelens/*.py).
// Pure module: everything goes through `exec(query, params) -> envelope`, where envelope is Relate's wire format
// ({columns, rows: [{col: value}], notifications, error}). Runs in a Web Worker with @relate/relate-wasm,
// and in Node for tests.

const ENUM_MAX = 25;
const SKIP_ENUM = new Set(["name", "eid", "description", "aliases"]);
const STOP = new Set(("the a an of in on and or for to is are was what which who how many with by at from that have has " +
  "their its as be list name names number count all any most least more less than each per").split(" "));
const CONNECTORS = new Set("of the and de la di van von in on at for to".split(" "));
const FUZZY_CUTOFF = 0.88;
const REPAIR_STATUSES = new Set(["01N50", "01N51", "01N52", "03N90"]);
const STR_RE = /'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"/g;
const CLAUSES_RE = /\b(OPTIONAL\s+MATCH|MATCH|WITH|UNWIND|RETURN|WHERE|ORDER\s+BY|SKIP|LIMIT)\b/i;
const AGG_RE = /\b(count|sum|avg|min|max|collect|stdev|percentile\w*)\s*\(/i;
const REL_RE = () => /\(\s*(\w*)\s*(?::\s*(\w+))?[^()]*?\)\s*(<)?-\s*\[\s*\w*\s*(?::\s*([\w|]+))?[^\]]*\]\s*-(>)?\s*(?=\(\s*(\w*)\s*(?::\s*(\w+))?)/g;

export const norm = (s) => String(s).toLowerCase().replace(/[^\p{L}\p{N}_\s]/gu, " ").replace(/\s+/g, " ").trim();
const rowsOf = (env) => (env.rows || []).map((r) => (env.columns || Object.keys(r)).map((c) => r[c]));
const uniq = (xs) => [...new Set(xs)];

export function simpleType(t) {
  t = t.replaceAll(" NOT NULL", "").trim().toUpperCase();
  const m = t.match(/^LIST<(.+)>$/);
  if (m) return `list[${simpleType(m[1])}]`;
  return { STRING: "str", INTEGER: "int", FLOAT: "float", BOOLEAN: "bool", DATE: "date" }[t] || t.toLowerCase();
}

// ------------------------------------------------------------------ context (introspection)
export function buildContext(exec) {
  const q = (cypher, params) => {
    const env = exec(cypher, params);
    if (env.error) throw new Error(`${env.error}\n  in: ${cypher}`);
    return rowsOf(env);
  };
  const nodeProps = {};
  for (const [lab] of q("CALL db.labels()")) nodeProps[lab] = {};
  for (const [, labs, prop, types] of q("CALL db.schema.nodeTypeProperties()"))
    if (prop) for (const lab of labs) (nodeProps[lab] ??= {})[prop] = types?.length ? simpleType(types[0]) : "any";
  const relProps = {};
  for (const [t] of q("CALL db.relationshipTypes()")) relProps[t] = {};
  for (const [rt, prop, types] of q("CALL db.schema.relTypeProperties()"))
    if (prop) (relProps[rt.replace(/^\[:|\]$/g, "")] ??= {})[prop] = types?.length ? simpleType(types[0]) : "any";
  const relPairs = {};
  for (const [s, t, o] of q("MATCH (a)-[r]->(b) RETURN DISTINCT labels(a)[0] AS s, type(r) AS t, labels(b)[0] AS o"))
    (relPairs[t] ??= []).push([s, o]);
  const namesByLabel = {};
  for (const [lab, nm] of q("MATCH (n) WHERE n.name IS NOT NULL RETURN labels(n)[0] AS l, n.name AS nm"))
    (namesByLabel[lab] ??= []).push(String(nm));
  const enums = {};
  for (const [lab, props] of Object.entries(nodeProps))
    for (const [p, t] of Object.entries(props)) {
      if (SKIP_ENUM.has(p) || (t !== "str" && t !== "list[str]")) continue;
      const proj = t === "list[str]" ? `UNWIND n.\`${p}\` AS v` : `WITH n.\`${p}\` AS v`;
      const vals = q(`MATCH (n:\`${lab}\`) WHERE n.\`${p}\` IS NOT NULL ${proj} RETURN DISTINCT v LIMIT ${ENUM_MAX + 1}`).map((r) => String(r[0]));
      if (vals.length && vals.length <= ENUM_MAX) enums[`${lab}.${p}`] = vals.sort();
    }
  const deg = {};
  for (const [nm, d] of q("MATCH (n)-[r]-() WHERE n.name IS NOT NULL RETURN n.name AS nm, count(r) AS d")) deg[nm] = (deg[nm] || 0) + d;
  const edgeExamples = {};
  const relCardinality = {};
  for (const [rt, pairs] of Object.entries(relPairs)) {
    for (const [sl, ol] of pairs) {
      const rows = q(`MATCH (a:\`${sl}\`)-[:\`${rt}\`]->(b:\`${ol}\`) WHERE a.name IS NOT NULL AND b.name IS NOT NULL RETURN a.name, b.name LIMIT 5000`);
      const seen = new Set();
      const cand = rows.filter(([a, b]) => a !== b && !seen.has(a + "\u0000" + b) && seen.add(a + "\u0000" + b))
        .sort((x, y) => (deg[y[0]] || 0) + (deg[y[1]] || 0) - (deg[x[0]] || 0) - (deg[x[1]] || 0));
      for (const [a, b] of cand.slice(0, sl === ol ? 2 : 1)) (edgeExamples[rt] ??= []).push([sl, a, ol, b]);
    }
    if (pairs.length === 1 && pairs[0][0] === pairs[0][1]) {
      const [sl, ol] = pairs[0];
      const mo = q(`MATCH (a:\`${sl}\`)-[:\`${rt}\`]->(b:\`${ol}\`) WITH a, count(b) AS c RETURN avg(c), max(c)`);
      const mi = q(`MATCH (a:\`${sl}\`)-[:\`${rt}\`]->(b:\`${ol}\`) WITH b, count(a) AS c RETURN avg(c), max(c)`);
      const avgOut = Number(mo?.[0]?.[0] || 0), maxOut = Number(mo?.[0]?.[1] || 0);
      const avgIn = Number(mi?.[0]?.[0] || 0), maxIn = Number(mi?.[0]?.[1] || 0);
      if (maxOut === 1 && maxIn >= 2) relCardinality[rt] = `many-to-one (each :${sl} has at most 1 outgoing :${rt})`;
      else if (maxIn === 1 && maxOut >= 2) relCardinality[rt] = `one-to-many (each :${ol} has at most 1 incoming :${rt})`;
      else if (avgOut > 0 && avgOut < 1.1 && avgIn >= 1.4 && maxIn >= 5)
        relCardinality[rt] = `mostly many-to-one (avg ${avgOut.toFixed(2)} outgoing vs up to ${maxIn} incoming per :${sl})`;
      else if (avgIn > 0 && avgIn < 1.1 && avgOut >= 1.4 && maxOut >= 5)
        relCardinality[rt] = `mostly one-to-many (up to ${maxOut} outgoing vs avg ${avgIn.toFixed(2)} incoming per :${ol})`;
    }
  }
  return finishContext({ nodeProps, relProps, relPairs, namesByLabel, enums, edgeExamples, relCardinality });
}

function finishContext(ctx) {
  ctx.nameSets = {}; ctx.dupNameSets = {}; ctx.dupNames = {}; ctx.nameIndex = new Map();
  for (const [lab, names] of Object.entries(ctx.namesByLabel)) {
    ctx.nameSets[lab] = new Set(names);
    const counts = {};
    for (const n of names) counts[n] = (counts[n] || 0) + 1;
    const shared = Object.entries(counts).filter(([, k]) => k > 1);
    ctx.dupNameSets[lab] = new Set(shared.map(([n]) => n));
    if (shared.length) ctx.dupNames[lab] = [shared.length, shared.reduce((s, [, k]) => s + k, 0)];
    for (const n of names) {
      const k = norm(n);
      if (!ctx.nameIndex.has(k)) ctx.nameIndex.set(k, new Map());
      ctx.nameIndex.get(k).set(n + "\u0000" + lab, [n, lab]);
    }
  }
  ctx.normNames = [...ctx.nameIndex.keys()].sort();
  return ctx;
}

export function schemaText(ctx) {
  const out = ["Node labels and properties:"];
  for (const [lab, props] of Object.entries(ctx.nodeProps)) {
    const ps = Object.entries(props).map(([k, v]) => `${k}: ${v}`).join(", ");
    out.push(`(:${lab}${ps ? ` {${ps}}` : ""})`);
  }
  out.push("Relationships (direction matters):");
  for (const [rt, pairs] of Object.entries(ctx.relPairs)) {
    const ps = Object.entries(ctx.relProps[rt] || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
    for (const [s, o] of [...pairs].sort()) out.push(`(:${s})-[:${rt}${ps ? ` {${ps}}` : ""}]->(:${o})`);
  }
  return out.join("\n");
}

export function hintsText(ctx) {
  const out = [];
  if (Object.keys(ctx.edgeExamples).length) {
    out.push("Real example edges from this graph (read each as: subject <relationship> object):");
    for (const [rt, exs] of Object.entries(ctx.edgeExamples))
      for (const [sl, a, ol, b] of exs) out.push(`- (:${sl} {name: ${JSON.stringify(a)}})-[:${rt}]->(:${ol} {name: ${JSON.stringify(b)}})   i.e. ${a} ${rt} ${b}`);
  }
  if (ctx.relCardinality && Object.keys(ctx.relCardinality).length) {
    out.push("Same-label edge cardinality: " + Object.entries(ctx.relCardinality).sort()
      .map(([rt, desc]) => `:${rt} is ${desc}`).join("; "));
  }
  const intervalRels = [];
  for (const [rt, props] of Object.entries(ctx.relProps || {}).sort())
    for (const [sp, ep] of [["start_year", "end_year"], ["start_date", "end_date"]])
      if (sp in props && ep in props) intervalRels.push(`:${rt} (${sp}, ${ep})`);
  if (intervalRels.length) {
    out.push(`Temporal intervals on ${intervalRels.join(", ")}: 'current'/'currently' means start property IS NOT NULL AND end property IS NULL.`);
  }
  const dups = Object.entries(ctx.dupNames);
  if (dups.length)
    out.push("Names are NOT unique for some labels: " + dups.map(([lab, [k, n]]) => `:${lab} has ${k} names shared by ${n} different nodes`).join("; ") +
      ". Group, count and de-duplicate by node (e.g. WITH DISTINCT n / WITH n, count(...)), never by name; use count(DISTINCT x) when paths can repeat.");
  return out.join("\n");
}

function indelRatio(a, b) {
  const m = a.length, n = b.length;
  if (!m && !n) return 1;
  if (!m || !n) return 0;
  let prev = Array.from({ length: n + 1 }, (_, j) => j);
  for (let i = 1; i <= m; i++) {
    const cur = [i];
    for (let j = 1; j <= n; j++) {
      cur.push(a[i - 1] === b[j - 1] ? prev[j - 1] : 1 + Math.min(prev[j], cur[j - 1]));
    }
    prev = cur;
  }
  return 1 - prev[n] / (m + n);
}

function hasUnmatchedProperNeighbor(idx, toks, ctx) {
  for (const nb of [idx - 1, idx + 1]) {
    if (nb > 0 && nb < toks.length) {
      const nt = toks[nb][0];
      const nk = norm(nt);
      if (/^[\p{Lu}]/u.test(nt) && !STOP.has(nk) && !ctx.nameIndex.has(nk)) return true;
    }
  }
  return false;
}

// ------------------------------------------------------------------ linking
export function link(question, ctx) {
  const toks = [...question.matchAll(/[\p{L}\p{N}_'’.\-&]+/gu)];
  const found = [];
  for (let i = 0; i < toks.length; i++)
    for (let j = Math.min(toks.length, i + 10); j > i; j--) {
      const key = norm(question.slice(toks[i].index, toks[j - 1].index + toks[j - 1][0].length));
      const hits = key && ctx.nameIndex.get(key);
      if (!hits) continue;
      if (j - i === 1) {
        const t = toks[i][0];
        const small = [...hits.values()].some(([, lab]) => ctx.namesByLabel[lab].length <= 50);
        if (STOP.has(key) || key.length < 3 || !(/^[\p{Lu}]/u.test(t) || /\d/.test(t) || small)) continue;
        if (!small && hasUnmatchedProperNeighbor(i, toks, ctx)) continue;
      }
      found.push([i, j, [...hits.values()].sort()]);
      break;
    }
  found.sort((a, b) => (b[1] - b[0]) - (a[1] - a[0]) || a[0] - b[0]);
  const used = new Set(); const entities = [];
  for (const [i, j, hits] of found) {
    if ([...Array(j - i).keys()].some((k) => used.has(i + k))) continue;
    for (let k = i; k < j; k++) used.add(k);
    for (const h of hits.slice(0, 4)) if (!entities.some((e) => e[0] === h[0] && e[1] === h[1])) entities.push(h);
  }
  // Fuzzy fallback for misspelled proper nouns or omitted "universe" suffix
  const labelWords = new Set(Object.keys(ctx.nodeProps).flatMap((l) => [norm(l), norm(l) + "s"]));
  const skipSingle = new Set([...STOP, ...[...STOP].map((w) => w + "s"), ...labelWords]);
  const normNames = ctx.normNames || [...ctx.nameIndex.keys()].sort();
  let i = 0;
  while (i < toks.length) {
    const t0 = toks[i][0];
    if (used.has(i) || !(/^[\p{Lu}]/u.test(t0) || /\d/.test(t0))) { i++; continue; }
    if (i === 0 && STOP.has(norm(t0))) { i++; continue; }
    let j = i + 1;
    while (j < toks.length && !used.has(j) && j - i < 6) {
      const tj = toks[j][0];
      if (/^[\p{Lu}]/u.test(tj) || /\d/.test(tj)) j++;
      else if (CONNECTORS.has(norm(tj)) && j + 1 < toks.length && !used.has(j + 1) &&
        (/^[\p{Lu}]/u.test(toks[j + 1][0]) || /\d/.test(toks[j + 1][0]))) j++;
      else break;
    }
    let matched = false;
    for (let end = j; end > i; end--) {
      const key = norm(question.slice(toks[i].index, toks[end - 1].index + toks[end - 1][0].length));
      if (!key || STOP.has(key)) continue;
      const uHits = ctx.nameIndex.get(key + " universe");
      if (uHits && (end - i >= 2 || (i > 0 && !skipSingle.has(key)))) {
        for (const h of [...uHits.values()].sort().slice(0, 4))
          if (!entities.some((e) => e[0] === h[0] && e[1] === h[1])) entities.push(h);
        for (let k = i; k < end; k++) used.add(k);
        i = end; matched = true; break;
      }
      const multi = key.includes(" ");
      if ((multi && key.length >= 5) || (!multi && i > 0 && key.length >= 6 && !skipSingle.has(key) && end - i === j - i && !hasUnmatchedProperNeighbor(i, toks, ctx))) {
        let bestKey = null, bestScore = FUZZY_CUTOFF;
        for (const nk of normNames) {
          if (Math.abs(nk.length - key.length) > Math.ceil((nk.length + key.length) * (1 - FUZZY_CUTOFF)) + 1) continue;
          const sc = indelRatio(key, nk);
          if (sc >= bestScore) { bestScore = sc; bestKey = nk; }
        }
        if (bestKey) {
          for (const h of [...ctx.nameIndex.get(bestKey).values()].sort().slice(0, 4))
            if (!entities.some((e) => e[0] === h[0] && e[1] === h[1])) entities.push(h);
          for (let k = i; k < end; k++) used.add(k);
          i = end; matched = true; break;
        }
      }
    }
    if (!matched) i++;
  }
  const qn = ` ${norm(question)} `;
  const categorical = Object.entries(ctx.enums).map(([key, vals]) =>
    [key, vals, vals.filter((v) => norm(v).length >= 3 && qn.includes(` ${norm(v)} `))]);
  return { entities: entities.slice(0, 15), categorical };
}

export function linksText(links) {
  const out = [];
  if (links.entities.length) {
    out.push("Entities from the question that exist in the graph (use these exact names):");
    for (const [n, lab] of links.entities) out.push(`- ${JSON.stringify(n)} (:${lab})`);
  }
  if (links.categorical.length) {
    out.push("All values of categorical properties:");
    for (const [key, vals, hit] of links.categorical) out.push(`- ${key} ∈ ${JSON.stringify(vals)}${hit.length ? `  (question mentions: ${JSON.stringify(hit)})` : ""}`);
  }
  return out.join("\n");
}

// ------------------------------------------------------------------ checks
const strip = (q) => q.replace(STR_RE, "''");
const maskLiterals = (q) => q.replace(STR_RE, (m) => m[0] + "_".repeat(m.length - 2) + m[m.length - 1]);
function stripMaps(body) {
  let prev;
  do { prev = body; body = body.replace(/\{[^{}]*\}/g, " "); } while (prev !== body);
  return body;
}
function clauses(q) {
  const parts = stripMaps(strip(q)).split(CLAUSES_RE);
  const out = [];
  for (let i = 1; i < parts.length; i += 2) out.push([parts[i].toUpperCase().replace(/\s+/g, " "), parts[i + 1] || ""]);
  return out;
}
function rawClauses(q) {
  const masked = maskLiterals(q);
  const ms = [...masked.matchAll(new RegExp(CLAUSES_RE.source, "gi"))];
  const out = [];
  for (let i = 0; i < ms.length; i++) {
    const end = i + 1 < ms.length ? ms[i + 1].index : q.length;
    out.push([ms[i][1].toUpperCase().replace(/\s+/g, " "), q.slice(ms[i].index + ms[i][0].length, end)]);
  }
  return out;
}
export function splitItems(text) {
  const items = []; let depth = 0; let cur = "";
  for (const ch of text) {
    if ("([{".includes(ch)) depth++;
    if (")]}".includes(ch)) depth--;
    if (ch === "," && depth === 0) { items.push(cur.trim()); cur = ""; } else cur += ch;
  }
  if (cur.trim()) items.push(cur.trim());
  return items;
}

export function bindings(q, ctx) {
  const body = strip(q); const varLabel = {}; const varRel = {};
  for (const m of body.matchAll(/\(\s*([A-Za-z_]\w*)?\s*((?::\s*`?\w+`?\s*)+)/g)) {
    const labs = m[2].split(":").map((x) => x.replace(/[\s`]/g, "")).filter(Boolean);
    if (m[1] && labs.length && ctx.nodeProps[labs[0]]) varLabel[m[1]] = labs[0];
  }
  for (const m of body.matchAll(/\[\s*([A-Za-z_]\w*)?\s*:\s*([\w|:`]+)/g)) {
    const types = m[2].split("|").map((t) => t.replace(/[\s`:]/g, "")).filter(Boolean);
    if (m[1] && types.length === 1 && ctx.relProps[types[0]]) varRel[m[1]] = types[0];
  }
  return [varLabel, varRel];
}

const hasPair = (pairs, s, o) => (pairs || []).some(([a, b]) => a === s && b === o);

export function schemaIssues(q, ctx) {
  const issues = []; const body = strip(q);
  const labels = Object.keys(ctx.nodeProps).sort(); const types = Object.keys(ctx.relProps).sort();
  for (const m of body.matchAll(/\(\s*([A-Za-z_]\w*)?\s*((?::\s*`?\w+`?\s*)+)/g))
    for (const lab of m[2].split(":").map((x) => x.replace(/[\s`]/g, "")).filter(Boolean))
      if (!ctx.nodeProps[lab]) issues.push(`Unknown node label :${lab}. Valid labels: ${JSON.stringify(labels)}`);
  for (const m of body.matchAll(/\[\s*([A-Za-z_]\w*)?\s*:\s*([\w|:`]+)/g))
    for (const t of m[2].split("|").map((t) => t.replace(/[\s`:]/g, "")).filter(Boolean))
      if (!ctx.relProps[t]) issues.push(`Unknown relationship type :${t}. Valid types: ${JSON.stringify(types)}`);
  const [varLabel, varRel] = bindings(q, ctx);
  for (const m of body.matchAll(REL_RE())) {
    let [, lv, ll, back, rt, fwd, rv, rl] = m;
    ll = ll || varLabel[lv || ""]; rl = rl || varLabel[rv || ""];
    if (!(ll && rl && rt && ctx.relPairs[rt]) || (back && fwd) || !(back || fwd)) continue;
    const [subj, obj] = fwd ? [ll, rl] : [rl, ll];
    const pairs = ctx.relPairs[rt];
    if (hasPair(pairs, subj, obj)) continue;
    if (hasPair(pairs, obj, subj)) issues.push(`Direction reversed: :${rt} goes (:${obj})-[:${rt}]->(:${subj}), not (:${subj})-[:${rt}]->(:${obj}).`);
    else issues.push(`Relationship :${rt} does not connect :${subj} to :${obj}. It connects ${pairs.map(([a, b]) => `(:${a})-[:${rt}]->(:${b})`).join(", ")}.`);
  }
  for (const m of body.matchAll(/\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)\b/g)) {
    const [, v, p] = m;
    if (varLabel[v] && !(p in ctx.nodeProps[varLabel[v]]))
      issues.push(`Property ${p} does not exist on :${varLabel[v]}. Valid: ${JSON.stringify(Object.keys(ctx.nodeProps[varLabel[v]]).sort())}`);
    else if (!varLabel[v] && varRel[v] && !(p in ctx.relProps[varRel[v]]))
      issues.push(`Property ${p} does not exist on :${varRel[v]}. Valid: ${JSON.stringify(Object.keys(ctx.relProps[varRel[v]]).sort())}`);
  }
  issues.push(...returnIssues(q, ctx));
  return issues;
}

export function returnIssues(q, ctx) {
  const masked = maskLiterals(q);
  const starts = [...masked.matchAll(/\bRETURN\b/gi)].map((x) => x.index + x[0].length);
  if (!starts.length) return [];
  const start = starts[starts.length - 1];
  const tail = /\b(ORDER\s+BY|SKIP|LIMIT|UNION)\b/i.exec(masked.slice(start));
  const end = tail ? start + tail.index : q.length;
  const seg = masked.slice(start, end).replace(/^\s*DISTINCT\b/i, "");
  const [varLabel] = bindings(q, ctx);
  for (const [k, text] of clauses(q.slice(0, start))) {
    if (k === "WITH") {
      for (const m of text.matchAll(/([^,]+?)\s+AS\s+([A-Za-z_]\w*)\b/gi))
        if (m[1].trim() !== m[2]) delete varLabel[m[2]];
    }
  }
  const issues = [];
  for (const item of splitItems(seg)) {
    const m = /^([A-Za-z_]\w*)(?:\s+AS\s+\w+)?$/i.exec(item.trim());
    if (m) {
      const lab = varLabel[m[1]];
      if (lab && "name" in (ctx.nodeProps[lab] || {}))
        issues.push(`RETURN returns the whole node ${m[1]} (:${lab}); return a property such as ${m[1]}.name instead.`);
    }
  }
  return issues;
}

function similarity(a, b) {
  const grams = (s) => { s = ` ${s.toLowerCase()} `; const g = new Set(); for (let i = 0; i < s.length - 2; i++) g.add(s.slice(i, i + 3)); return g; };
  const A = grams(a); const B = grams(b); let inter = 0;
  for (const g of A) if (B.has(g)) inter++;
  return (2 * inter) / (A.size + B.size || 1);
}
export const closest = (value, names, k = 3) =>
  uniq(names).map((n) => [similarity(value, n), n]).sort((x, y) => y[0] - x[0]).slice(0, k).map(([, n]) => n);

export function valueIssues(q, ctx) {
  const issues = []; const [varLabel, varRel] = bindings(q, ctx); const lits = [];
  for (const m of q.matchAll(/\(\s*(\w*)\s*:\s*(\w+)\s*\{[^}]*?\bname\s*:\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")/g)) lits.push([m[2], m[3] ?? m[4]]);
  for (const m of q.matchAll(/\b([A-Za-z_]\w*)\.name\s*=\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")/g))
    if (varLabel[m[1]]) lits.push([varLabel[m[1]], m[2] ?? m[3]]);
  for (let [lab, val] of lits) {
    val = val.replace(/\\'/g, "'").replace(/\\"/g, '"');
    if (ctx.nameSets[lab] && !ctx.nameSets[lab].has(val))
      issues.push(`No :${lab} node is named ${JSON.stringify(val)}. Closest existing names: ${JSON.stringify(closest(val, ctx.namesByLabel[lab]))}`);
  }
  for (const m of q.matchAll(/\b([A-Za-z_]\w*)\.(\w+)\s*=\s*'((?:[^'\\]|\\.)*)'/g)) {
    const owner = varLabel[m[1]] || varRel[m[1]]; const vals = ctx.enums[`${owner}.${m[2]}`];
    if (owner && vals && !vals.includes(m[3])) issues.push(`Value ${JSON.stringify(m[3])} never occurs in ${owner}.${m[2]}. Existing values: ${JSON.stringify(vals)}`);
  }
  return issues;
}

const isAnchoredText = (text) => /\{[^}]*\bname\s*:|\b[A-Za-z_]\w*\.name\s*=/.test(text);

export function crossMatchIssues(q) {
  if (/\bUNION\b|\bCALL\s*\{/i.test(q)) return [];
  let bound = new Set(); const issues = []; let n = 0; let anchoredSoFar = true;
  const raw = rawClauses(q);
  for (let idx = 0; idx < raw.length; idx++) {
    const [k, origText] = raw[idx];
    const rawText = maskLiterals(origText);
    const text = stripMaps(rawText);
    if (k === "MATCH" || k === "OPTIONAL MATCH") {
      n++;
      const whereTxt = idx + 1 < raw.length && raw[idx + 1][0] === "WHERE" ? maskLiterals(raw[idx + 1][1]) : "";
      const thisAnchored = isAnchoredText(rawText + " " + whereTxt);
      const vs = new Set([...text.matchAll(/\(\s*([A-Za-z_]\w*)/g), ...text.matchAll(/\[\s*([A-Za-z_]\w*)/g),
        ...text.matchAll(/\b([A-Za-z_]\w*)\s*=\s*\(/g)].map((m) => m[1]));
      if (n > 1 && ![...vs].some((v) => bound.has(v)) && !(anchoredSoFar && thisAnchored))
        issues.push(`${k} clause #${n} shares no variable with the earlier part of the query, so it pairs every earlier row with every row it finds (a cross product). Reuse an earlier variable to connect the patterns.`);
      anchoredSoFar = anchoredSoFar && thisAnchored;
      for (const v of vs) bound.add(v);
    } else if (k === "WITH") {
      const t = text.replace(/^\s*DISTINCT\b/i, "").trim();
      if (t.startsWith("*")) continue;
      bound = new Set([...t.matchAll(/\bAS\s+([A-Za-z_]\w*)/gi)].map((m) => m[1]));
      for (const item of t.split(",").map((x) => x.trim())) if (/^[A-Za-z_]\w*$/.test(item)) bound.add(item);
    } else if (k === "UNWIND") {
      const m = text.match(/\bAS\s+([A-Za-z_]\w*)/i);
      if (m) bound.add(m[1]);
    }
  }
  return issues;
}

// MATCH (a {name: 'X'}), (b {name: 'Y'}): a deliberate cross product of single named nodes (comparisons), not a bug.
export function anchoredCrossProduct(q) {
  const masked = maskLiterals(q); let found = false;
  const re = /\bMATCH\b([\s\S]*?)(?=\b(?:OPTIONAL\s+MATCH|MATCH|WITH|UNWIND|RETURN|WHERE|ORDER\s+BY|CALL|UNION)\b|$)/gi;
  for (const m of masked.matchAll(re)) {
    const parts = splitItems(m[1]);
    if (parts.length < 2) continue;
    found = true;
    if (!parts.every((p) => /\{[^}]*\bname\s*:/.test(p))) return false;
  }
  return found;
}

const TEMPORAL_FIELDS = new Set(["year", "quarter", "month", "week", "weekyear", "day", "ordinaldate", "dayofweek",
  "dayofquarter", "hour", "minute", "second", "millisecond", "microsecond", "nanosecond", "timezone", "offset",
  "epochseconds", "epochmillis"]);
// Relate's EXPLAIN reports `d.year` on a date value as an unknown property key (01N52); it is a valid accessor.
function temporalAccessor(n) {
  const m = /property key `(\w+)`/.exec(n.description || "");
  return n.gql_status === "01N52" && Boolean(m) && TEMPORAL_FIELDS.has(m[1].toLowerCase());
}

export function explainIssues(env, cypher = "") {
  if (env.error) return [`EXPLAIN failed: ${env.error}`];
  const skipCross = Boolean(cypher) && anchoredCrossProduct(cypher);
  return (env.notifications || []).filter((n) => REPAIR_STATUSES.has(n.gql_status) && !(skipCross && n.gql_status === "03N90")
    && !temporalAccessor(n))
    .map((n) => `Database warning ${n.gql_status}: ${n.description}`);
}

export function nameGroupingIssues(q, rows, ctx) {
  if (!Object.keys(ctx.dupNames).length) return [];
  const [varLabel] = bindings(q, ctx); const issues = [];
  const cells = new Set(rows.flat().filter((c) => typeof c === "string"));
  for (const [k, text] of clauses(q)) {
    if (k !== "WITH" && k !== "RETURN") continue;
    const distinct = /^\s*DISTINCT\b/i.test(text);
    const items = splitItems(text.replace(/^\s*DISTINCT\b/i, ""));
    const hasAgg = items.some((i) => AGG_RE.test(i));
    if (!hasAgg && !distinct) continue;
    const keys = items.filter((i) => !AGG_RE.test(i));
    const bare = new Set(keys.map((i) => i.split(/\s+AS\s+/i)[0].trim()));
    for (const i of keys) {
      const m = i.trim().match(/^([A-Za-z_]\w*)\.name(?:\s+AS\s+\w+)?$/i);
      if (!m || bare.has(m[1])) continue;
      const lab = varLabel[m[1]];
      const hits = lab && ctx.dupNames[lab] ? [...cells].filter((c) => ctx.dupNameSets[lab].has(c)).sort() : [];
      if (hits.length)
        issues.push(`${k} ${hasAgg ? "groups by" : "de-duplicates by"} ${m[1]}.name, but some :${lab} names belong to several different nodes, so those nodes get merged into one row. Group/de-duplicate by the node instead (e.g. WITH ${m[1]}, ... or WITH DISTINCT ${m[1]}) and return ${m[1]}.name afterwards. The result contains ${hits.length} such shared name(s), e.g. ${JSON.stringify(hits.slice(0, 3))}.`);
    }
  }
  return uniq(issues);
}

export function directionIssues(q, rows, ctx, run) {
  if (rows.length) return [];
  const masked = maskLiterals(q); const [varLabel] = bindings(q, ctx); const issues = [];
  for (const m of masked.matchAll(REL_RE())) {
    let [, lv, ll, back, rt, fwd, rv, rl] = m;
    ll = ll || varLabel[lv || ""]; rl = rl || varLabel[rv || ""];
    if (!rt || rt.includes("|") || !back === !fwd || !ll || ll !== rl || !hasPair(ctx.relPairs[rt], ll, ll)) continue;
    const a = m[0].match(/(<)?-\s*\[[^\]]*\]\s*-(>)?\s*$/);
    if (!a) continue;
    const s0 = m.index + a.index; const e0 = m.index + m[0].length;
    const inner = q.slice(s0, e0).match(/\[[^\]]*\]/)[0];
    const q2 = q.slice(0, s0) + (back ? `-${inner}->` : `<-${inner}-`) + " " + q.slice(e0);
    const r = run(q2);
    if (!r.error && r.rows?.length) {
      const ex = (ctx.edgeExamples[rt] || []).find(([sl, , ol]) => sl === ll && ol === ll);
      issues.push(`The query returns no rows, but with :${rt} reversed it returns ${r.rows.length}. (:${ll})-[:${rt}]->(:${ll}) reads 'subject ${rt} object'; check which side is which.${ex ? ` For example, (${ex[1]})-[:${rt}]->(${ex[3]}) means: ${ex[1]} ${rt} ${ex[3]}.` : ""}`);
    }
  }
  return issues;
}

const varTokens = (name) => new Set(name.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().match(/[a-z]+/g) || []);

export function roleDirectionIssues(q, ctx) {
  const body = strip(q);
  const [varLabel] = bindings(q, ctx);
  const issues = [];
  for (const m of body.matchAll(REL_RE())) {
    let [, lv, ll, back, rt, fwd, rv, rl] = m;
    if (!lv || !rv || !rt || rt.includes("|") || Boolean(back) === Boolean(fwd)) continue;
    ll = ll || varLabel[lv]; rl = rl || varLabel[rv];
    if (!ll || ll !== rl || !hasPair(ctx.relPairs[rt], ll, ll)) continue;
    const [subjVar, objVar] = fwd ? [lv, rv] : [rv, lv];
    const stoks = varTokens(subjVar), otoks = varTokens(objVar);
    let bad = false;
    const mHas = /^has([A-Z]\w*)$/.exec(rt);
    if (mHas) {
      const role = mHas[1].toLowerCase();
      bad = (stoks.has(role) && !otoks.has(role)) ||
        (["father", "mother", "parent"].includes(role) && ["child", "children", "son", "daughter", "kid"].some((w) => otoks.has(w))) ||
        (role === "student" && ["teacher", "teachers", "master", "mentor"].some((w) => otoks.has(w)));
    } else if (/^\w+?By$/.test(rt)) {
      bad = ["killer", "killers", "murderer", "assassin"].some((w) => stoks.has(w)) || ["victim", "victims"].some((w) => otoks.has(w));
    }
    if (bad) {
      const ex = (ctx.edgeExamples[rt] || []).find(([sl, , ol]) => sl === ll && ol === ll);
      issues.push(`Role/direction contradiction on :${rt}: (${subjVar})-[:${rt}]->(${objVar}) puts the wrong role on the arrow; (:${ll})-[:${rt}]->(:${ll}) reads 'subject ${rt} object'.${ex ? ` For example, (${ex[1]})-[:${rt}]->(${ex[3]}) means: ${ex[1]} ${rt} ${ex[3]}.` : ""}`);
    }
  }
  return issues;
}

export function pinnedCountIssues(q, ctx) {
  const masked = maskLiterals(q);
  if (/\bUNION\b|\bCALL\s*\{/i.test(masked)) return [];
  const [varLabel] = bindings(q, ctx);
  const pinned = new Set();
  for (const m of masked.matchAll(/\(\s*([A-Za-z_]\w*)\s*(?::\s*\w+)?\s*\{[^}]*\bname\s*:/g)) pinned.add(m[1]);
  for (const [k, txt] of rawClauses(q)) {
    if (k === "WHERE") {
      const tm = maskLiterals(txt);
      if (/\bOR\b/i.test(tm)) continue;
      for (const m of tm.matchAll(/\b([A-Za-z_]\w*)\.name\s*=/g)) pinned.add(m[1]);
    }
  }
  const issues = [];
  const flagged = new Set();
  for (const [k, txt] of rawClauses(q)) {
    if (k !== "WITH" && k !== "RETURN") continue;
    const items = splitItems(maskLiterals(txt).replace(/^\s*DISTINCT\b/i, ""));
    for (const v of [...pinned].sort()) {
      const lab = varLabel[v];
      if (flagged.has(v) || !lab) continue;
      const re = new RegExp(`\\bcount\\s*\\(\\s*(DISTINCT\\s+)?${v}\\s*\\)`, "i");
      const hit = items.map((it) => it.match(re)).find(Boolean);
      if (!hit) continue;
      // count(v) without DISTINCT counts rows; it is only always 1 when rows are grouped per another node.
      const groupedByOther = items.some((it) => !AGG_RE.test(it)
        && [...it.split(/\s+AS\s+/i)[0].matchAll(/\b([A-Za-z_]\w*)\b/g)].some((m) => m[1] !== v && Object.hasOwn(varLabel, m[1])));
      if (hit[1] || groupedByOther) {
        flagged.add(v);
        issues.push(`Variable ${v} is filtered to a single name and then counted with count(... ${v}), which is always 1. Keep the filter on one variable and count related :${lab} nodes with a separate OPTIONAL MATCH variable.`);
      }
    }
  }
  return issues;
}

export const staticIssues = (q, ctx) => uniq([
  ...schemaIssues(q, ctx), ...roleDirectionIssues(q, ctx), ...pinnedCountIssues(q, ctx),
  ...valueIssues(q, ctx), ...crossMatchIssues(q),
]);

function splitAnd(whereText) {
  const masked = maskLiterals(whereText);
  let depth = 0; const cuts = [0];
  for (let i = 0; i < masked.length; i++) {
    const ch = masked[i];
    if ("([{".includes(ch)) depth++;
    else if (")]}".includes(ch)) depth = Math.max(0, depth - 1);
    else if (depth === 0 && masked.slice(i, i + 3).toUpperCase() === "AND") {
      const prevOk = i === 0 || !/\w/.test(masked[i - 1]);
      const nextOk = i + 3 === masked.length || !/\w/.test(masked[i + 3]);
      if (prevOk && nextOk) { cuts.push(i, i + 3); i += 2; }
    }
  }
  cuts.push(whereText.length);
  const out = [];
  for (let i = 0; i < cuts.length; i += 2) {
    const s = whereText.slice(cuts[i], cuts[i + 1]).trim();
    if (s) out.push(s);
  }
  return out;
}

function hopPrefixes(seg) {
  const masked = maskLiterals(seg);
  const nodeEnds = [];
  let paren = 0, bracket = 0, brace = 0;
  for (let i = 0; i < masked.length; i++) {
    const ch = masked[i];
    if (ch === "(") paren++;
    else if (ch === ")") { paren = Math.max(0, paren - 1); if (paren === 0 && bracket === 0 && brace === 0) nodeEnds.push(i + 1); }
    else if (ch === "[") bracket++;
    else if (ch === "]") bracket = Math.max(0, bracket - 1);
    else if (ch === "{") brace++;
    else if (ch === "}") brace = Math.max(0, brace - 1);
  }
  return nodeEnds.length <= 2 ? [] : nodeEnds.slice(1).map((end) => seg.slice(0, end).trim());
}

export function explainEmpty(q, _ctx, exec) {
  const masked = maskLiterals(q);
  if (/\bUNION\b|\bCALL\s*\{/i.test(masked)) return [];
  const ret = /\bRETURN\b/i.exec(masked);
  if (!ret) return [];
  const body = q.slice(0, ret.index).trim();
  const bodyMasked = masked.slice(0, ret.index);
  const clauseMatches = [...bodyMasked.matchAll(new RegExp(CLAUSES_RE.source, "gi"))];
  if (!clauseMatches.length) return [];
  const lastM = clauseMatches[clauseMatches.length - 1];
  const lastKw = lastM[1].toUpperCase().replace(/\s+/g, " ");
  const matchPart = lastKw === "WHERE" ? body.slice(0, lastM.index).trim() : body;
  const wherePart = lastKw === "WHERE" ? body.slice(lastM.index + lastM[0].length).trim() : "";

  const countOf = (sub) => {
    const r = exec(`RETURN COUNT { ${sub} } AS c`);
    return !r.error && r.rows?.length ? Number(Object.values(r.rows[0])[0]) : null;
  };
  const topoCount = countOf(matchPart);
  if (topoCount === null) return [];

  if (topoCount === 0) {
    const segs = rawClauses(body).filter(([k]) => k === "MATCH").flatMap(([, txt]) => splitItems(txt));
    if (!segs.length) return ["The MATCH pattern returned 0 rows."];
    const notes = []; let allPos = true;
    for (const seg of segs) {
      const c = countOf(`MATCH ${seg}`);
      if (c === null) continue;
      if (c === 0) {
        allPos = false;
        const prefixes = hopPrefixes(seg);
        if (prefixes.length) {
          let prevC = null; let hit = false;
          for (let h = 0; h < prefixes.length; h++) {
            const hc = countOf(`MATCH ${prefixes[h]}`);
            if (hc === 0) {
              const tail = prevC !== null ? ` (hop ${h} matched ${prevC})` : "";
              notes.push(`Empty at hop ${h + 1}: MATCH ${prefixes[h]} matched 0 rows${tail}.`);
              hit = true; break;
            }
            prevC = hc;
          }
          if (!hit) notes.push(`Empty pattern: MATCH ${seg} matched 0 rows.`);
        } else {
          notes.push(`Empty pattern: MATCH ${seg} matched 0 rows.`);
        }
      }
    }
    if (notes.length) return notes;
    if (allPos && segs.length > 1) return ["Each MATCH pattern matches rows individually, but no single node satisfies all patterns together."];
    return ["The MATCH topology returned 0 rows."];
  }

  if (!wherePart) return [];
  const conjuncts = splitAnd(wherePart);
  if (!conjuncts.length) return [];
  const counts = [];
  for (const conj of conjuncts) {
    const c = countOf(`${matchPart} WHERE ${conj}`);
    if (c !== null) counts.push([conj, c]);
  }
  if (!counts.length) return [];
  const zeros = counts.filter(([, c]) => c === 0).map(([conj]) => conj);
  if (zeros.length) return zeros.map((conj) => `Empty at filter (out of ${topoCount} pattern matches): WHERE ${conj} matched 0 rows.`);
  if (counts.length >= 2) {
    const summary = counts.map(([conj, c]) => `${conj} (${c})`).join(", ");
    return [`Likely empty: pattern matches ${topoCount} row(s) and each condition matches individually [${summary}], but no result satisfies all conditions together.`];
  }
  return [];
}

// ------------------------------------------------------------------ pipeline
export const PROMPT = (schema, grounding, question) => `You translate questions into Cypher for a property-graph database (Neo4j-compatible Cypher).

Graph schema:
${schema}
${grounding ? `\n${grounding}\n` : ""}
Question: ${question}

Write one read-only Cypher query that answers the question. Return only the query, no explanation. Return only the properties or values asked for (e.g. n.name rather than the bare node n, and no extra columns).`;

export const REPAIR = (base, query, issues) => `${base}

Your previous query:
${query}

Checking it against the database found these problems:
${issues.map((i) => `- ${i}`).join("\n")}

Write a corrected query. Return only the query, no explanation.`;

export function extractCypher(text) {
  text = text.replace(/<think>[\s\S]*?<\/think>/g, "");
  const m = text.match(/```[\w-]*[ \t]*\n?([\s\S]*?)```/);
  // an unpaired fence: small models often open one and never close it, or close one they never opened
  const body = m ? m[1] : text.replace(/^\s*```[\w-]*[ \t]*\n?/, "").split("```")[0];
  return body.trim().replace(/;\s*$/, "").trim();
}

export function checkQuery(cypher, ctx, exec) {
  return uniq([...staticIssues(cypher, ctx), ...explainIssues(exec("EXPLAIN " + cypher), cypher)]);
}

// --- result-aware de-duplication (mirrors checks.dedupe_rewrite / is_pure_dedupe)
const EXPR_KEYWORDS = new Set(["AS", "AND", "OR", "NOT", "XOR", "NULL", "TRUE", "FALSE", "IS", "IN", "CASE", "WHEN", "THEN",
  "ELSE", "END", "STARTS", "ENDS", "WITH", "CONTAINS", "DISTINCT"]);
const rowKey = (r) => JSON.stringify(r);
export function dedupeRewrite(q, rows, ctx) {
  if (rows.length < 2 || new Set(rows.map(rowKey)).size === rows.length) return null;
  const m = maskLiterals(q);
  if (/\bUNION\b|\bCALL\s*\{/i.test(m)) return null;
  const rets = [...m.matchAll(/\bRETURN\b/gi)];
  if (!rets.length) return null;
  const kw = rets[rets.length - 1]; const start = kw.index + kw[0].length;
  const tail = /\b(ORDER\s+BY|SKIP|LIMIT)\b/i.exec(m.slice(start));
  const body = tail ? m.slice(start, start + tail.index) : m.slice(start);
  if (/^\s*DISTINCT\b/i.test(body) || AGG_RE.test(body)) return null;
  const [varLabel] = bindings(q, ctx);
  const used = new Set();
  for (const item of splitItems(body)) {
    const expr = item.split(/\s+AS\s+/i)[0];
    for (const t of expr.matchAll(/(?<![.\w$])([A-Za-z_]\w*)\b(?!\s*\()/g)) {
      const tok = t[1];
      if (EXPR_KEYWORDS.has(tok.toUpperCase()) || !tok.replace(/_/g, "")) continue;
      if (!Object.hasOwn(varLabel, tok)) return null;
      used.add(tok);
    }
  }
  if (!used.size) return null;
  return `${q.slice(0, kw.index)}WITH DISTINCT ${[...used].sort().join(", ")}\n${q.slice(kw.index)}`;
}
export function isPureDedupe(rows, newRows) {
  if (!(newRows.length > 0 && newRows.length < rows.length)) return false;
  const a = new Set(rows.map(rowKey)); const b = new Set(newRows.map(rowKey));
  return a.size === b.size && [...a].every((k) => b.has(k));
}

export async function ask(question, ctx, exec, complete, { hints = true, maxRepairs = 2, onStep = () => {} } = {}) {
  const links = link(question, ctx);
  const grounding = [hints ? hintsText(ctx) : "", linksText(links)].filter(Boolean).join("\n");
  const base = PROMPT(schemaText(ctx), grounding, question);
  let calls = 0; let seconds = 0;
  const generate = async (prompt) => {
    const t = performance.now(); const text = await complete(prompt);
    calls++; seconds += (performance.now() - t) / 1000;
    return extractCypher(text);
  };
  onStep({ type: "linked", entities: links.entities });
  let cypher = await generate(base);
  const attempts = []; let result = null;
  for (let rnd = 0; rnd <= maxRepairs; rnd++) {
    let issues = checkQuery(cypher, ctx, exec);
    result = null;
    if (!issues.length) {
      result = exec(cypher);
      if (result.error) issues = [`Execution failed: ${result.error}`];
      else {
        const rows = rowsOf(result);
        issues = [...nameGroupingIssues(cypher, rows, ctx), ...directionIssues(cypher, rows, ctx, (c) => exec(c))];
      }
    }
    attempts.push({ cypher, issues });
    onStep({ type: "attempt", cypher, issues });
    if (!issues.length || rnd === maxRepairs) break;
    cypher = await generate(REPAIR(base, cypher, issues));
  }
  if (!result) result = exec(cypher);
  let rows = result.error ? [] : rowsOf(result);
  const dedupeNotes = [];
  if (!result.error && !attempts[attempts.length - 1].issues.length) {
    const q2 = dedupeRewrite(cypher, rows, ctx);
    const r2 = q2 ? exec(q2) : null;
    if (r2 && !r2.error && isPureDedupe(rows, rowsOf(r2))) {
      dedupeNotes.push(`Removed ${rows.length - rowsOf(r2).length} repeated row(s): the same nodes were reached by several paths, so the query now de-duplicates by node.`);
      cypher = q2; result = r2; rows = rowsOf(r2);
    }
  }
  let details = null, notes = [];
  if (rows.length) ({ details, notes } = disambiguate(cypher, rows, ctx, exec));
  else if (!result.error) notes = explainEmpty(cypher, ctx, exec);
  notes = [...dedupeNotes, ...notes];
  return { question, cypher, status: result.error ? "error" : rows.length ? "ok" : "empty", columns: result.columns || [],
    rows, rowDetails: details, notes, error: result.error, entities: links.entities, attempts, llmCalls: calls, llmSeconds: Math.round(seconds * 10) / 10 };
}

// --- disambiguation: rows whose names are shared by several nodes get each node's description
const DESCRIBING_PROPS = ["description", "summary", "title"];
export function augmentReturn(q, ctx, varLabel) {
  if (/\bUNION\b/i.test(q)) return null;
  const m = maskLiterals(q);
  const starts = [...m.matchAll(/\bRETURN\b/gi)].map((x) => x.index + x[0].length);
  if (!starts.length) return null;
  const start = starts[starts.length - 1];
  const tail = /\b(ORDER\s+BY|SKIP|LIMIT)\b/i.exec(m.slice(start));
  const end = tail ? start + tail.index : q.length;
  const segment = q.slice(start, end);
  const distinct = /^\s*DISTINCT\b/i.exec(segment);
  const body = distinct ? segment.slice(distinct[0].length) : segment;
  const items = splitItems(body);
  if (items.length !== splitItems(maskLiterals(body)).length) return null;
  const out = []; const added = [];
  items.forEach((item, i) => {
    out.push(item);
    const mm = /^([A-Za-z_]\w*)\.name(?:\s+AS\s+(\w+))?$/i.exec(item.trim());
    const lab = mm && varLabel[mm[1]];
    const prop = lab && ctx.dupNames[lab] ? DESCRIBING_PROPS.find((p) => p in (ctx.nodeProps[lab] || {})) : null;
    if (prop) { out.push(`${mm[1]}.${prop} AS __about_${i}`); added.push([i, lab]); }
  });
  if (!added.length) return null;
  return { cypher: q.slice(0, start) + (distinct ? " DISTINCT " : " ") + out.join(", ") + " " + q.slice(end), added };
}

export function disambiguate(cypher, rows, ctx, exec) {
  const cells = new Set(rows.flat().filter((c) => typeof c === "string"));
  const shared = Object.fromEntries(Object.entries(ctx.dupNameSets).map(([lab, names]) => [lab, [...cells].filter((c) => names.has(c)).sort()])
    .filter(([, names]) => names.length));
  if (!Object.keys(shared).length) return { details: null, notes: [] };
  const aug = augmentReturn(cypher, ctx, bindings(cypher, ctx)[0]);
  if (aug) {
    const r2 = exec(aug.cypher);
    const rows2 = r2.error ? [] : rowsOf(r2);
    if (!r2.error && rows2.length === rows.length) {
      const aboutPos = aug.added.map(([i], k) => i + k + 1);
      const base = rows2.map((r) => r.filter((_, j) => !aboutPos.includes(j)));
      if (JSON.stringify(base) === JSON.stringify(rows)) {
        const details = rows2.map((r) => Object.fromEntries(aug.added.map(([i, lab], k) => [i, r[aboutPos[k]], lab])
          .filter(([i, about, lab]) => about != null && shared[lab]?.includes(r[i])).map(([i, about]) => [i, about])));
        return { details, notes: [] };
      }
    }
  }
  const notes = Object.entries(shared).flatMap(([lab, names]) => names.slice(0, 5).map((nm) =>
    `"${nm}" refers to ${ctx.namesByLabel[lab].filter((x) => x === nm).length} different :${lab} nodes.`));
  return { details: null, notes };
}

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "0.0.0.0", "[::1]", "::1", "host.docker.internal"]);

export function isLocalEndpoint(baseUrl) {
  let host = "";
  try { host = new URL(baseUrl).hostname; } catch { return false; }
  return LOCAL_HOSTS.has(host) || host.endsWith(".localhost") || host.endsWith(".local");
}

// Hosted APIs (OpenAI, Gemini's OpenAI-compatible endpoint) reject fields local servers accept: drop or rename the one
// the provider complained about. Mirrors relatelens.llm.adapt_body. Returns true if the body changed.
export function adaptBody(body, errorText) {
  const err = errorText.toLowerCase();
  if ("chat_template_kwargs" in body && (err.includes("chat_template_kwargs") || err.includes("unrecognized") || err.includes("unknown name"))) {
    delete body.chat_template_kwargs; return true;
  }
  if ("max_tokens" in body && err.includes("max_tokens")) {
    body.max_completion_tokens = body.max_tokens; delete body.max_tokens; return true;
  }
  if ("temperature" in body && err.includes("temperature")) { delete body.temperature; return true; }
  return false;
}

export function openAICompat({ baseUrl, model, apiKey, thinking = false, fetchFn = fetch }) {
  const fixes = [];  // provider errors seen so far; replayed onto later request bodies
  return async (prompt) => {
    const body = { model, messages: [{ role: "user", content: prompt }], temperature: 0, max_tokens: 4096 };
    if (isLocalEndpoint(baseUrl)) body.chat_template_kwargs = { enable_thinking: thinking };
    for (const e of fixes) adaptBody(body, e);
    for (let adaptations = 0; ; adaptations++) {
      const r = await fetchFn(`${baseUrl.replace(/\/$/, "")}/chat/completions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(apiKey ? { Authorization: `Bearer ${apiKey}` } : {}) },
        body: JSON.stringify(body),
      });
      if (!r.ok) {
        const text = await r.text();
        if (r.status === 400 && adaptations < 3 && adaptBody(body, text)) { fixes.push(text); continue; }
        throw new Error(`LLM endpoint returned ${r.status}: ${text.slice(0, 300)}`);
      }
      const d = await r.json();
      return d.choices?.[0]?.message?.content || "";
    }
  };
}
