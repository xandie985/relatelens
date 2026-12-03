#!/usr/bin/env python3
"""Evaluate RelateLens on CypherBench with per-stage ablations, fault-tolerant resume, and a Markdown ledger.

The benchmark data is not shipped with this repo. Point the script at a CypherBench `test.json` and a directory
of Relate graphs named `<domain>.rl` (one per CypherBench domain).

Fault-tolerant resumption:
  - Every completed `(qid, arm)` record is flushed + fsynced immediately to `<out>/<tag>.jsonl`.
  - On restart or after an interruption (Ctrl+C, SIGTERM, server crash), truncated/corrupt trailing JSONL lines
    are automatically repaired and already-completed `(qid, arm)` pairs are skipped.
  - Pass `--retry-errors` to re-run previously errored `(qid, arm)` entries.
  - Pass `--log-md eval/RUNS.md` (default) to maintain a structured Markdown ledger of setup, LLMs, results, and files.

Arms (comma-separated with --arms):
  baseline    full schema, zero-shot, no linking, no checks, no repair
  full        everything on
  no_hints    full minus example edges / duplicate-name notes
  no_link     full minus entity / categorical-value linking
  no_checks   full minus pre-execution checks (static + EXPLAIN); repair only on execution errors
  no_post     full minus the result-aware name-grouping check

Example:
  python scripts/eval_cypherbench.py --questions path/to/test.json --graphs path/to/graphs \\
      --base-url http://localhost:8080/v1 --model qwen --arms baseline,full --tag all844
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import random
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from relatelens import GraphContext, OpenAICompatLLM, RelateLens  # noqa: E402
from relatelens.scoring import mcnemar_exact, rows_match, rows_match_lenient  # noqa: E402

ARMS = {
    "baseline": dict(hints=False, linking=False, checks=False, postcheck=False, max_repairs=0),
    "full": dict(),
    "no_hints": dict(hints=False),
    "no_link": dict(linking=False),
    "no_checks": dict(checks=False),
    "no_post": dict(postcheck=False),
}
DEFAULT_DOMAINS = "flight_accident,nba,fictional_character"
REPO_ROOT = Path(__file__).resolve().parents[1]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, stderr=subprocess.DEVNULL, text=True
        )
        return out.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _rel_link(target: Path, base_dir: Path) -> str:
    try:
        rel = os.path.relpath(target.resolve(), base_dir.resolve())
        return rel.replace(os.sep, "/")
    except ValueError:
        return str(target)


def load_existing_records(rec_path: Path, *, retry_errors: bool = False) -> tuple[list[dict], set[tuple[str, str]], int]:
    """Read JSONL records tolerating truncated/corrupt lines, deduplicating by (qid, arm)."""
    if not rec_path.exists():
        return [], set(), 0
    by_key: dict[tuple[str, str], dict] = {}
    raw_valid = 0
    corrupt = 0
    dropped_errors = 0
    for line in rec_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except json.JSONDecodeError:
            corrupt += 1
            continue
        if not isinstance(rec, dict) or "qid" not in rec or "arm" not in rec:
            corrupt += 1
            continue
        raw_valid += 1
        if retry_errors and (rec.get("status") == "error" or rec.get("error")):
            dropped_errors += 1
            by_key.pop((rec["qid"], rec["arm"]), None)
            continue
        by_key[(rec["qid"], rec["arm"])] = rec

    clean = list(by_key.values())
    if corrupt > 0 or len(clean) != raw_valid or dropped_errors > 0:
        payload = "".join(json.dumps(r, default=str) + "\n" for r in clean)
        _atomic_write(rec_path, payload)
        print(
            f"Recovered {rec_path}: kept {len(clean)} valid record(s), "
            f"dropped {corrupt} corrupt line(s), {dropped_errors} retried error(s).",
            flush=True,
        )
    return clean, set(by_key.keys()), corrupt


def load_questions(path: Path, domains: list[str], n: int, seed: int) -> list[dict]:
    data = [r for r in json.loads(path.read_text()) if r["graph"] in domains]
    data.sort(key=lambda r: (domains.index(r["graph"]), r["qid"]))
    if not n or n >= len(data):
        return data
    by = defaultdict(list)
    for r in data:
        by[r["graph"]].append(r)
    quota = {d: round(n * len(by[d]) / len(data)) for d in domains}
    quota[domains[-1]] += n - sum(quota.values())
    rng = random.Random(seed)
    return [q for d in domains for q in rng.sample(by[d], quota[d])]


def summarize(recs: list[dict], arms: list[str]) -> dict:
    qids = sorted({r["qid"] for r in recs})
    by = {(r["qid"], r["arm"]): r for r in recs}
    complete = [q for q in qids if all((q, a) in by for a in arms)]
    out: dict = {"n_questions": len(complete), "arms": {}}
    for a in arms:
        rs = [by[(q, a)] for q in complete]
        n = len(rs) or 1
        out["arms"][a] = {
            "ex": round(100 * sum(r["correct"] for r in rs) / n, 1),
            "ex_lenient": round(100 * sum(r["correct_lenient"] for r in rs) / n, 1),
            "per_domain": {d: round(100 * sum(r["correct"] for r in rs if r["graph"] == d)
                                    / max(1, sum(r["graph"] == d for r in rs)), 1)
                           for d in sorted({r["graph"] for r in rs})},
            "status": dict(Counter(r["status"] for r in rs)),
            "repaired": sum(r["repaired"] for r in rs),
            "llm_calls": sum(r["llm_calls"] for r in rs),
            "tokens_in": sum(r["usage"].get("in", 0) for r in rs),
            "llm_seconds": round(sum(r["llm_seconds"] for r in rs), 1),
        }
        if a != "baseline" and "baseline" in arms:
            b = sum(by[(q, a)]["correct"] and not by[(q, "baseline")]["correct"] for q in complete)
            c = sum(by[(q, "baseline")]["correct"] and not by[(q, a)]["correct"] for q in complete)
            out["arms"][a]["vs_baseline"] = {"gain_pts": round(100 * (b - c) / max(1, len(complete)), 1),
                                             "only_this": b, "only_baseline": c, "mcnemar_p": float(f"{mcnemar_exact(b, c):.3g}")}
    return out


def _fmt_endpoints_summary(endpoints: list[tuple[str | None, str | None]], recs: list[dict]) -> tuple[list[tuple[str, str, int]], str]:
    counts: Counter[tuple[str, str]] = Counter()
    for r in recs:
        ep = r.get("endpoint")
        mdl = r.get("model")
        if ep or mdl:
            counts[(str(ep or "-"), str(mdl or "-"))] += 1
    rows: list[tuple[str, str, int]] = []
    if counts:
        for (ep, mdl), cnt in sorted(counts.items()):
            rows.append((ep, mdl, cnt))
    else:
        for ep, mdl in endpoints:
            rows.append((str(ep or os.environ.get("RELATELENS_BASE_URL") or "http://localhost:8080/v1"),
                         str(mdl or os.environ.get("RELATELENS_MODEL") or "local"), 0))
    short = ", ".join(sorted({mdl for _, mdl, _ in rows if mdl})) or "-"
    return rows, short


def _render_run_block(
    *,
    tag: str,
    status_label: str,
    updated_at: str,
    git_commit: str,
    domains: list[str],
    target_n: int,
    sample_desc: str | int,
    seed: int,
    arms: list[str],
    n_workers: int,
    thinking: bool,
    endpoints: list[tuple[str | None, str | None]],
    recs: list[dict],
    summary: dict[str, Any],
    rec_path: Path,
    summary_path: Path,
    log_md_path: Path,
    command: str,
    reasoning_effort: str | None = None,
    notes: str = "",
    max_tokens: int = 4096,
) -> str:
    n_done = summary.get("n_questions", 0)
    ep_rows, models_short = _fmt_endpoints_summary(endpoints, recs)
    base_ex = summary["arms"].get("baseline", {}).get("ex")
    full_ex = summary["arms"].get("full", {}).get("ex")
    vs = summary["arms"].get("full", {}).get("vs_baseline") or {}
    gain_str = f"{vs['gain_pts']:+.1f} (p={vs['mcnemar_p']})" if "gain_pts" in vs else "-"

    md_dir = log_md_path.parent
    rec_rel = _rel_link(rec_path, md_dir)
    sum_rel = _rel_link(summary_path, md_dir)
    log_file = rec_path.with_suffix(".log")
    log_rel = _rel_link(log_file, md_dir) if log_file.exists() else None

    meta = {
        "tag": tag,
        "status": f"{status_label} ({n_done}/{target_n})" if target_n else status_label,
        "commit": git_commit,
        "questions": f"{n_done}/{target_n}" if target_n else str(n_done),
        "baseline_ex": f"{base_ex:.1f}%" if isinstance(base_ex, (int, float)) else "-",
        "full_ex": f"{full_ex:.1f}%" if isinstance(full_ex, (int, float)) else "-",
        "gain": gain_str,
        "models": models_short,
        "summary_link": f"[{summary_path.name}]({sum_rel})",
    }

    lines = [
        f"<!-- RUN:{tag}:START -->",
        f"<!-- META:{json.dumps(meta, ensure_ascii=False)} -->",
        f"### Run: `{tag}`",
        "",
        f"- **Status:** `{status_label}` ({n_done} / {target_n} complete questions)",
        f"- **Last Updated (UTC):** `{updated_at}`",
        f"- **Git Commit:** `{git_commit}`",
        f"- **Setup:** domains=`{','.join(domains)}`, sample=`{sample_desc}`, seed=`{seed}`, "
        f"arms=`{','.join(arms)}`, workers=`{n_workers}`, temperature=`0`, thinking=`{'on' if thinking else 'off'}`"
        + (f", reasoning_effort=`{reasoning_effort}`" if reasoning_effort else "")
        + (f", max_tokens=`{max_tokens}`" if max_tokens != 4096 else ""),
    ]
    if notes:
        lines.append(f"- **Notes:** {notes}")
    lines += [
        "",
        "**Reproduce / Resume Command:**",
        "```bash",
        command,
        "```",
        "",
        "**LLM Endpoints:**",
        "",
        "| Endpoint URL | Model ID | Recorded Calls |",
        "|---|---|---:|",
    ]
    for ep, mdl, cnt in ep_rows:
        lines.append(f"| `{ep}` | `{mdl}` | {cnt if cnt else '—'} |")

    lines += [
        "",
        "**Results:**",
        "",
        "| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |",
        "|---|---:|---:|---|---|---:|---:|---:|---:|---|",
    ]
    for arm in arms:
        d = summary["arms"].get(arm)
        if not d:
            continue
        dom_str = ", ".join(f"{k}: {v}%" for k, v in d["per_domain"].items()) or "—"
        st = d["status"]
        st_str = f"{st.get('ok', 0)}/{st.get('empty', 0)}/{st.get('error', 0)}"
        vs_b = d.get("vs_baseline")
        vs_str = f"{vs_b['gain_pts']:+.1f} ({vs_b['only_this']}/{vs_b['only_baseline']}, p={vs_b['mcnemar_p']})" if vs_b else "—"
        lines.append(
            f"| `{arm}` | **{d['ex']}%** | {d['ex_lenient']}% | {dom_str} | {st_str} | {d['repaired']} | "
            f"{d['llm_calls']} | {d['tokens_in']:,} | {d['llm_seconds']}s | {vs_str} |"
        )

    lines += [
        "",
        "**Artifact File Locations:**",
        f"- Records JSONL: [`{rec_rel}`]({rec_rel})",
        f"- Summary JSON: [`{sum_rel}`]({sum_rel})",
    ]
    if log_rel:
        lines.append(f"- Run Log: [`{log_rel}`]({log_rel})")
    lines += [f"<!-- RUN:{tag}:END -->"]
    return "\n".join(lines)


def update_runs_markdown(log_md_path: Path, **kwargs: Any) -> None:
    """Insert or update the `<tag>` run record in `eval/RUNS.md` and rebuild the top summary index."""
    header = (
        "# RelateLens Evaluation Runs Ledger\n\n"
        "Reproducible log of benchmark runs, LLM endpoint configurations, results, and artifact locations.\n"
        "Maintained automatically by `scripts/eval_cypherbench.py`; interrupted runs can be resumed cleanly from `<tag>.jsonl`.\n\n"
        "## Summary Index\n\n"
        "<!-- INDEX:START -->\n"
        "<!-- INDEX:END -->\n\n"
        "---\n\n"
        "## Run Details\n"
    )
    doc = log_md_path.read_text(encoding="utf-8") if log_md_path.exists() else header
    tag = kwargs["tag"]
    block = _render_run_block(log_md_path=log_md_path, **kwargs)
    pat = re.compile(rf"<!-- RUN:{re.escape(tag)}:START -->.*?<!-- RUN:{re.escape(tag)}:END -->", re.S)
    if pat.search(doc):
        doc = pat.sub(lambda _m: block, doc, count=1)
    else:
        doc = doc.rstrip() + "\n\n" + block + "\n"

    metas = []
    for m in re.finditer(r"<!-- META:(\{.*?\}) -->", doc):
        try:
            metas.append(json.loads(m.group(1)))
        except json.JSONDecodeError:
            pass
    index_lines = [
        "<!-- INDEX:START -->",
        "| Run Tag | Status | Commit | Questions | Baseline EX | Full EX | Gain | Models | Summary |",
        "|---|---|---|---:|---:|---:|---|---|---|",
    ]
    for m in metas:
        index_lines.append(
            f"| [`{m['tag']}`](#run-{re.sub(r'[^a-z0-9_-]', '', m['tag'].lower())}) | {m['status']} | `{m['commit']}` | "
            f"{m['questions']} | {m['baseline_ex']} | {m['full_ex']} | {m['gain']} | `{m['models']}` | {m['summary_link']} |"
        )
    index_lines.append("<!-- INDEX:END -->")
    doc = re.sub(r"<!-- INDEX:START -->.*?<!-- INDEX:END -->", "\n".join(index_lines), doc, count=1, flags=re.S)
    _atomic_write(log_md_path, doc)


def _parse_endpoints(spec_str: str | None, base_url: str | None, model: str | None) -> list[tuple[str | None, str | None]]:
    if not spec_str:
        return [(base_url, model)]
    endpoints: list[tuple[str | None, str | None]] = []
    for spec in spec_str.split(","):
        spec = spec.strip()
        if not spec:
            continue
        if "|" in spec:
            u, m = spec.split("|", 1)
            endpoints.append((u.strip(), m.strip()))
        else:
            endpoints.append((spec, model))
    return endpoints or [(base_url, model)]


def _reconstruct_command(a: argparse.Namespace, arms: list[str]) -> str:
    parts = ["python", "scripts/eval_cypherbench.py"]
    # File names only: the ledger is committed, and local paths would leak the machine's directory layout
    parts += ["--questions", Path(a.questions).name if a.questions else "test.json"]
    parts += ["--graphs", f"{Path(a.graphs).name}/" if a.graphs else "graphs/"]
    if a.domains != DEFAULT_DOMAINS:
        parts += ["--domains", a.domains]
    if a.n:
        parts += ["--n", str(a.n)]
    if a.seed != 42:
        parts += ["--seed", str(a.seed)]
    arms_str = ",".join(arms)
    if arms_str != "baseline,full":
        parts += ["--arms", arms_str]
    if a.endpoints:
        parts += ["--endpoints", a.endpoints]
    else:
        if a.base_url:
            parts += ["--base-url", a.base_url]
        if a.model:
            parts += ["--model", a.model]
    if a.workers:
        parts += ["--workers", str(a.workers)]
    if a.thinking:
        parts.append("--thinking")
    if a.reasoning_effort:
        parts += ["--reasoning-effort", a.reasoning_effort]
    if a.max_tokens != 4096:
        parts += ["--max-tokens", str(a.max_tokens)]
    if a.sampler:
        parts += ["--sampler", shlex.quote(json.dumps(a.sampler))]
    if str(a.out) != "eval/results":
        parts += ["--out", str(a.out)]
    parts += ["--tag", a.tag]
    return " ".join(shlex.quote(p) for p in parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", type=Path, help="CypherBench test.json (required unless --summary-only)")
    ap.add_argument("--graphs", type=Path, help="directory of <domain>.rl files (required unless --summary-only)")
    ap.add_argument("--domains", default=DEFAULT_DOMAINS)
    ap.add_argument("--n", type=int, default=0, help="stratified sample size (0 = all questions)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--arms", default="baseline,full")
    ap.add_argument("--base-url")
    ap.add_argument("--model")
    ap.add_argument("--endpoints", help="comma-separated base_url|model pairs for parallel evaluation across multiple LLM servers")
    ap.add_argument("--workers", type=int, default=0, help="concurrent evaluation workers (default: len(endpoints) or 1)")
    ap.add_argument("--thinking", action="store_true")
    ap.add_argument("--reasoning-effort", help="reasoning_effort sent to OpenAI-compatible APIs (e.g. low, medium, high)")
    ap.add_argument("--max-tokens", type=int, default=4096,
                    help="output token cap per LLM call (default 4096); a lower cap stops small models' repetition loops early")
    ap.add_argument("--sampler", type=json.loads, default=None,
                    help='JSON of extra sampler fields sent with every request, e.g. \'{"dry_multiplier": 0.8}\'')
    ap.add_argument("--retry-errors", action="store_true", help="re-run any (qid, arm) records that ended with an error")
    ap.add_argument("--out", type=Path, default=Path("eval/results"))
    ap.add_argument("--tag", default="run")
    ap.add_argument("--log-md", type=lambda s: Path(s) if s.strip() else None, default=Path("eval/RUNS.md"), help="Markdown experiment ledger path (empty to disable)")
    ap.add_argument("--commit-label", default="", help="override git commit label recorded in RUNS.md")
    ap.add_argument("--notes", default="", help="optional notes stored in RUNS.md")
    ap.add_argument("--summary-only", action="store_true", help="recompute summary and update RUNS.md from existing records")
    a = ap.parse_args(argv)

    if not a.summary_only and (not a.questions or not a.graphs):
        ap.error("--questions and --graphs are required unless --summary-only is passed")

    domains = [d.strip() for d in a.domains.split(",") if d.strip()]
    arms = [x.strip() for x in a.arms.split(",") if x.strip()]
    unknown = [x for x in arms if x not in ARMS]
    if unknown:
        ap.error(f"unknown arms {unknown}; choose from {sorted(ARMS)}")
    a.out.mkdir(parents=True, exist_ok=True)
    rec_path = a.out / f"{a.tag}.jsonl"
    sum_path = a.out / f"{a.tag}_summary.json"

    recs, done, _corrupt = load_existing_records(rec_path, retry_errors=a.retry_errors)
    existing_sum = json.loads(sum_path.read_text()) if sum_path.exists() else {}
    if a.summary_only and not a.questions:
        if "domains" in existing_sum:
            domains = existing_sum["domains"]
        if "arms" in existing_sum and a.arms == "baseline,full":
            arms = list(existing_sum["arms"].keys())
        qids = sorted({r["qid"] for r in recs})
        questions = [{"qid": qid} for qid in qids]
        target_n = len(qids)
    else:
        questions = load_questions(a.questions, domains, a.n, a.seed)
        target_n = len(questions)

    endpoints = _parse_endpoints(a.endpoints, a.base_url, a.model)
    n_workers = max(1, a.workers or len(endpoints))
    git_sha = a.commit_label or _git_commit()
    cmd_str = _reconstruct_command(a, arms)
    qset = {q["qid"] for q in questions}
    recs_by_key = {(r["qid"], r["arm"]): r for r in recs}
    io_lock = threading.Lock()

    def build_and_flush_checkpoint(status_label: str) -> dict[str, Any]:
        cur_recs = [r for r in recs_by_key.values() if r["arm"] in arms and r["qid"] in qset]
        summary = summarize(cur_recs, arms)
        summary.update(tag=a.tag, domains=domains, sample=a.n or existing_sum.get("sample", "all"), seed=a.seed)
        summary["status_info"] = {
            "status": status_label,
            "complete_questions": summary["n_questions"],
            "target_questions": target_n,
            "is_complete": summary["n_questions"] == target_n,
            "updated_at": _utc_now(),
            "git_commit": git_sha,
        }
        _atomic_write(sum_path, json.dumps(summary, indent=2) + "\n")
        if a.log_md:
            update_runs_markdown(
                a.log_md,
                tag=a.tag,
                status_label=status_label,
                updated_at=summary["status_info"]["updated_at"],
                git_commit=git_sha,
                domains=domains,
                target_n=target_n,
                sample_desc=summary["sample"],
                seed=a.seed,
                arms=arms,
                n_workers=n_workers,
                thinking=a.thinking,
                endpoints=endpoints,
                recs=cur_recs,
                summary=summary,
                rec_path=rec_path,
                summary_path=sum_path,
                command=cmd_str,
                reasoning_effort=a.reasoning_effort,
                notes=a.notes,
                max_tokens=a.max_tokens,
            )
        return summary

    interrupted = False
    if not a.summary_only:
        todo = [q for q in questions if any((q["qid"], arm) not in done for arm in arms)]
        print(
            f"{len(questions)} questions ({len(questions) - len(todo)} already complete, {len(todo)} remaining), "
            f"arms={arms}, workers={n_workers}, endpoints={endpoints}",
            flush=True,
        )
        ctxs: dict[str, GraphContext] = {d: GraphContext.from_db(a.graphs / f"{d}.rl") for d in domains}
        counter_lock = threading.Lock()
        idx_iter = iter(enumerate(todo, 1))
        t0 = time.time()
        completed_q = 0
        stop_event = threading.Event()
        prev_handlers: dict[int, Any] = {}

        def _on_signal(signum: int, _frame: Any) -> None:
            nonlocal interrupted
            if not stop_event.is_set():
                interrupted = True
                stop_event.set()
                print(f"\n[signal {signum}] Stopping after in-flight calls and saving checkpoint...", flush=True)
            else:
                raise KeyboardInterrupt

        is_main = threading.current_thread() is threading.main_thread()
        if is_main:
            for sig in (signal.SIGINT, signal.SIGTERM):
                prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _on_signal)

        def run_worker(worker_id: int) -> None:
            nonlocal completed_q
            base_url, model = endpoints[worker_id % len(endpoints)]
            llm = OpenAICompatLLM(base_url=base_url, model=model, thinking=a.thinking,
                                  reasoning_effort=a.reasoning_effort, max_tokens=a.max_tokens,
                                  extra_body=a.sampler)
            resolved_ep = base_url or os.environ.get("RELATELENS_BASE_URL") or "http://localhost:8080/v1"
            resolved_model = model or llm.model
            lenses: dict[tuple[str, str], RelateLens] = {}
            try:
                while not stop_event.is_set():
                    with counter_lock:
                        if stop_event.is_set():
                            break
                        item = next(idx_iter, None)
                    if item is None:
                        break
                    _k, q = item
                    d = q["graph"]
                    gold = json.loads(q["answer_json"])
                    marks = []
                    for arm in arms:
                        if stop_event.is_set():
                            break
                        if (q["qid"], arm) in done:
                            continue
                        if (d, arm) not in lenses:
                            lenses[(d, arm)] = RelateLens(a.graphs / f"{d}.rl", llm, context=ctxs[d], **ARMS[arm])
                        try:
                            ans = lenses[(d, arm)].ask(q["nl_question"])
                            rec = {
                                "status": ans.status,
                                "cypher": ans.cypher,
                                "n_rows": len(ans.rows),
                                "correct": ans.status != "error" and rows_match(ans.rows, gold),
                                "correct_lenient": ans.status != "error" and rows_match_lenient(ans.rows, gold),
                                "repaired": ans.repaired,
                                "attempts": [vars(x) for x in ans.attempts],
                                "llm_calls": ans.llm_calls,
                                "usage": ans.usage,
                                "llm_seconds": ans.llm_seconds,
                                "error": ans.error,
                                "endpoint": resolved_ep,
                                "model": resolved_model,
                                "timestamp": _utc_now(),
                                "git_commit": git_sha,
                            }
                            if a.sampler:
                                rec["sampler"] = a.sampler
                        except Exception as exc:  # noqa: BLE001  (LLM unreachable etc.: skip, retry on resume)
                            with io_lock:
                                print(f"  ! [w{worker_id}] {arm} {q['qid']}: {type(exc).__name__}: {exc}", flush=True)
                            continue
                        rec.update(qid=q["qid"], graph=d, arm=arm, question=q["nl_question"], gold_cypher=q["gold_cypher"])
                        with io_lock:
                            with rec_path.open("a", encoding="utf-8") as f:
                                f.write(json.dumps(rec, default=str) + "\n")
                                f.flush()
                                os.fsync(f.fileno())
                            done.add((q["qid"], arm))
                            recs_by_key[(q["qid"], arm)] = rec
                        marks.append(f"{arm}={'✓' if rec['correct'] else '✗'}")
                    with io_lock:
                        if marks:
                            completed_q += 1
                            rate = (time.time() - t0) / completed_q
                            print(
                                f"[{completed_q}/{len(todo)}] (w{worker_id}) {d:20s} {' '.join(marks)}  "
                                f"(~{rate * (len(todo) - completed_q) / 3600:.2f} h left)",
                                flush=True,
                            )
                            if completed_q % 5 == 0:
                                build_and_flush_checkpoint("IN_PROGRESS")
            finally:
                for lens in lenses.values():
                    lens.close()

        try:
            if todo:
                build_and_flush_checkpoint("IN_PROGRESS")
                with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
                    futs = [pool.submit(run_worker, wid) for wid in range(n_workers)]
                    for fut in futs:
                        fut.result()
        except KeyboardInterrupt:
            interrupted = True
            stop_event.set()
        finally:
            if is_main:
                for sig, prev in prev_handlers.items():
                    signal.signal(sig, prev)

    cur_complete = len({r["qid"] for r in recs_by_key.values() if r["arm"] in arms and r["qid"] in qset}
                       & {q["qid"] for q in questions if all((q["qid"], arm) in recs_by_key for arm in arms)})
    if interrupted:
        final_status = "INTERRUPTED"
    elif cur_complete < target_n:
        final_status = "PARTIAL"
    else:
        final_status = "COMPLETED"

    summary = build_and_flush_checkpoint(final_status)
    print(json.dumps(summary, indent=2))
    if interrupted:
        print(f"\nInterrupted cleanly. Resume from checkpoint with:\n  {cmd_str}", flush=True)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
