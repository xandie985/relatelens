# RelateLens Evaluation Runs Ledger

Reproducible log of benchmark runs, LLM endpoint configurations, results, and artifact locations.
Maintained automatically by `scripts/eval_cypherbench.py`; interrupted runs can be resumed cleanly from `<tag>.jsonl`.

## Summary Index

<!-- INDEX:START -->
| Run Tag | Status | Commit | Questions | Baseline EX | Full EX | Gain | Models | Summary |
|---|---|---|---:|---:|---:|---|---|---|
| [`qwen27b_all844`](#run-qwen27b_all844) | COMPLETED (844/844) | `2e769cf` | 844/844 | 61.8% | 75.9% | +14.1 (p=2e-20) | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | [qwen27b_all844_summary.json](results/qwen27b_all844_summary.json) |
| [`qwen27b_ablation100`](#run-qwen27b_ablation100) | COMPLETED (100/100) | `3c2b9d3` | 100/100 | 55.0% | 80.0% | +25.0 (p=4.17e-07) | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | [qwen27b_ablation100_summary.json](results/qwen27b_ablation100_summary.json) |
| [`qwen27b_dryrun200`](#run-qwen27b_dryrun200) | COMPLETED (200/200) | `cb80748+dirty` | 200/200 | 65.0% | 84.5% | +19.5 (p=2.78e-09) | `qwen3.8-27b-ud-q4-k-xl, unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | [qwen27b_dryrun200_summary.json](results/qwen27b_dryrun200_summary.json) |
| [`gemini4_hydrogen_med_dry50`](#run-gemini4_hydrogen_med_dry50) | COMPLETED (50/50) | `cb80748` | 50/50 | 90.0% | 96.0% | +6.0 (p=0.25) | `gemini-4-hydrogen` | [gemini4_hydrogen_med_dry50_summary.json](results/gemini4_hydrogen_med_dry50_summary.json) |
| [`gemini4_hydrogen_med_heldout_ta50`](#run-gemini4_hydrogen_med_heldout_ta50) | COMPLETED (50/50) | `78e87cd` | 50/50 | 94.0% | 98.0% | +4.0 (p=0.5) | `gemini-4-hydrogen` | [gemini4_hydrogen_med_heldout_ta50_summary.json](results/gemini4_hydrogen_med_heldout_ta50_summary.json) |
| [`qwen38_27b_heldout_ta50`](#run-qwen38_27b_heldout_ta50) | COMPLETED (50/50) | `13ca0c8` | 50/50 | 78.0% | 98.0% | +20.0 (p=0.00195) | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | [qwen38_27b_heldout_ta50_summary.json](results/qwen38_27b_heldout_ta50_summary.json) |
| [`k2horizon37b_heldout_ta50`](#run-k2horizon37b_heldout_ta50) | COMPLETED (50/50) | `1e7e4e0` | 50/50 | 54.0% | 70.0% | +16.0 (p=0.0574) | `IFM/K2-Horizon-3.7B-GGUF:Q4_K_M` | [k2horizon37b_heldout_ta50_summary.json](results/k2horizon37b_heldout_ta50_summary.json) |
<!-- INDEX:END -->

---

## Run Details

<!-- RUN:qwen27b_all844:START -->
<!-- META:{"tag": "qwen27b_all844", "status": "COMPLETED (844/844)", "commit": "2e769cf", "questions": "844/844", "baseline_ex": "61.8%", "full_ex": "75.9%", "gain": "+14.1 (p=2e-20)", "models": "unsloth/Qwen3.8-27B-GGUF:Q4_K_XL", "summary_link": "[qwen27b_all844_summary.json](results/qwen27b_all844_summary.json)"} -->
### Run: `qwen27b_all844`

- **Status:** `COMPLETED` (844 / 844 complete questions)
- **Last Updated (UTC):** `2026-11-23T00:35:05Z`
- **Git Commit:** `2e769cf`
- **Setup:** domains=`flight_accident,nba,fictional_character`, sample=`all`, seed=`42`, arms=`baseline,full`, workers=`1`, temperature=`0`, thinking=`off`
- **Notes:** Full 844-question CypherBench evaluation (historical baseline vs RelateLens)

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions test.json --graphs graphs/ --base-url http://localhost:8080/v1 --model unsloth/Qwen3.8-27B-GGUF:Q4_K_XL --tag qwen27b_all844
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `http://localhost:8080/v1` | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | — |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **61.8%** | 65.3% | fictional_character: 55.8%, flight_accident: 73.0%, nba: 62.6% | 712/106/26 | 0 | 844 | 326,548 | 14102.7s | — |
| `full` | **75.9%** | 79.9% | fictional_character: 67.0%, flight_accident: 85.7%, nba: 81.9% | 794/50/0 | 124 | 1019 | 1,087,522 | 27189.8s | +14.1 (148/29, p=2e-20) |

**Artifact File Locations:**
- Records JSONL: [`results/qwen27b_all844.jsonl`](results/qwen27b_all844.jsonl)
- Summary JSON: [`results/qwen27b_all844_summary.json`](results/qwen27b_all844_summary.json)
<!-- RUN:qwen27b_all844:END -->

<!-- RUN:qwen27b_ablation100:START -->
<!-- META:{"tag": "qwen27b_ablation100", "status": "COMPLETED (100/100)", "commit": "3c2b9d3", "questions": "100/100", "baseline_ex": "55.0%", "full_ex": "80.0%", "gain": "+25.0 (p=4.17e-07)", "models": "unsloth/Qwen3.8-27B-GGUF:Q4_K_XL", "summary_link": "[qwen27b_ablation100_summary.json](results/qwen27b_ablation100_summary.json)"} -->
### Run: `qwen27b_ablation100`

- **Status:** `COMPLETED` (100 / 100 complete questions)
- **Last Updated (UTC):** `2026-11-23T00:35:27Z`
- **Git Commit:** `3c2b9d3`
- **Setup:** domains=`flight_accident,nba,fictional_character`, sample=`100`, seed=`42`, arms=`baseline,full,no_hints,no_post,no_link,no_checks`, workers=`1`, temperature=`0`, thinking=`off`
- **Notes:** 100-question 6-arm stratified ablation (seed 42)

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions test.json --graphs graphs/ --n 100 --arms baseline,full,no_hints,no_post,no_link,no_checks --base-url http://localhost:8080/v1 --model unsloth/Qwen3.8-27B-GGUF:Q4_K_XL --tag qwen27b_ablation100
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `http://localhost:8080/v1` | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | — |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **55.0%** | 59.0% | fictional_character: 43.5%, flight_accident: 72.7%, nba: 59.4% | 81/17/2 | 0 | 100 | 38,738 | 1631.1s | — |
| `full` | **80.0%** | 83.0% | fictional_character: 71.7%, flight_accident: 86.4%, nba: 87.5% | 98/2/0 | 15 | 118 | 127,987 | 3214.0s | +25.0 (26/1, p=4.17e-07) |
| `no_hints` | **71.0%** | 74.0% | fictional_character: 60.9%, flight_accident: 86.4%, nba: 75.0% | 97/3/0 | 15 | 119 | 64,131 | 1792.1s | +16.0 (17/1, p=0.000145) |
| `no_post` | **74.0%** | 77.0% | fictional_character: 65.2%, flight_accident: 86.4%, nba: 78.1% | 96/4/0 | 4 | 107 | 113,581 | 932.1s | +19.0 (20/1, p=2.1e-05) |
| `no_link` | **75.0%** | 79.0% | fictional_character: 63.0%, flight_accident: 81.8%, nba: 87.5% | 95/5/0 | 19 | 122 | 118,345 | 2924.9s | +20.0 (22/2, p=3.59e-05) |
| `no_checks` | **80.0%** | 83.0% | fictional_character: 71.7%, flight_accident: 86.4%, nba: 87.5% | 98/2/0 | 12 | 112 | 120,745 | 2745.9s | +25.0 (26/1, p=4.17e-07) |

**Artifact File Locations:**
- Records JSONL: [`results/qwen27b_ablation100.jsonl`](results/qwen27b_ablation100.jsonl)
- Summary JSON: [`results/qwen27b_ablation100_summary.json`](results/qwen27b_ablation100_summary.json)
<!-- RUN:qwen27b_ablation100:END -->

<!-- RUN:qwen27b_dryrun200:START -->
<!-- META:{"tag": "qwen27b_dryrun200", "status": "COMPLETED (200/200)", "commit": "cb80748+dirty", "questions": "200/200", "baseline_ex": "65.0%", "full_ex": "84.5%", "gain": "+19.5 (p=2.78e-09)", "models": "qwen3.8-27b-ud-q4-k-xl, unsloth/Qwen3.8-27B-GGUF:Q4_K_XL", "summary_link": "[qwen27b_dryrun200_summary.json](results/qwen27b_dryrun200_summary.json)"} -->
### Run: `qwen27b_dryrun200`

- **Status:** `COMPLETED` (200 / 200 complete questions)
- **Last Updated (UTC):** `2026-11-23T01:27:07Z`
- **Git Commit:** `cb80748+dirty`
- **Setup:** domains=`flight_accident,nba,fictional_character`, sample=`200`, seed=`42`, arms=`baseline,full`, workers=`4`, temperature=`0`, thinking=`off`
- **Notes:** n=200 stratified (seed 42), 3 domains; paired baseline vs full; dual Qwen3.8-27B endpoints; 4 workers; current working tree

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions test.json --graphs graphs/ --n 200 --endpoints 'http://localhost:9931/v1|unsloth/Qwen3.8-27B-GGUF:Q4_K_XL,http://localhost:1111/v1|qwen3.8-27b-ud-q4-k-xl' --workers 4 --tag qwen27b_dryrun200
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `http://localhost:1111/v1` | `qwen3.8-27b-ud-q4-k-xl` | 328 |
| `http://localhost:9931/v1` | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | 72 |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **65.0%** | 68.0% | fictional_character: 57.1%, flight_accident: 80.0%, nba: 65.6% | 169/27/4 | 0 | 200 | 82,637 | 2037.1s | — |
| `full` | **84.5%** | 85.5% | fictional_character: 73.6%, flight_accident: 97.8%, nba: 90.6% | 196/3/1 | 30 | 232 | 258,186 | 2770.1s | +19.5 (43/4, p=2.78e-09) |

**Artifact File Locations:**
- Records JSONL: [`results/qwen27b_dryrun200.jsonl`](results/qwen27b_dryrun200.jsonl)
- Summary JSON: [`results/qwen27b_dryrun200_summary.json`](results/qwen27b_dryrun200_summary.json)
- Run Log: [`results/qwen27b_dryrun200.log`](results/qwen27b_dryrun200.log)
<!-- RUN:qwen27b_dryrun200:END -->

<!-- RUN:gemini4_hydrogen_med_dry50:START -->
<!-- META:{"tag": "gemini4_hydrogen_med_dry50", "status": "COMPLETED (50/50)", "commit": "cb80748", "questions": "50/50", "baseline_ex": "90.0%", "full_ex": "96.0%", "gain": "+6.0 (p=0.25)", "models": "gemini-4-hydrogen", "summary_link": "[gemini4_hydrogen_med_dry50_summary.json](results/gemini4_hydrogen_med_dry50_summary.json)"} -->
### Run: `gemini4_hydrogen_med_dry50`

- **Status:** `COMPLETED` (50 / 50 complete questions)
- **Last Updated (UTC):** `2026-12-02T20:38:45Z`
- **Git Commit:** `cb80748`
- **Setup:** domains=`flight_accident,nba,fictional_character`, sample=`50`, seed=`42`, arms=`baseline,full`, workers=`4`, temperature=`0`, thinking=`off`, reasoning_effort=`medium`
- **Notes:** 50-question stratified dry run on gemini-4-hydrogen (reasoning_effort=medium)

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions test.json --graphs graphs/ --n 50 --base-url https://generativelanguage.googleapis.com/v1beta/openai --model gemini-4-hydrogen --workers 4 --reasoning-effort medium --tag gemini4_hydrogen_med_dry50
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-4-hydrogen` | 100 |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **90.0%** | 90.0% | fictional_character: 82.6%, flight_accident: 100.0%, nba: 93.8% | 47/3/0 | 0 | 50 | 22,265 | 194.1s | — |
| `full` | **96.0%** | 96.0% | fictional_character: 95.7%, flight_accident: 100.0%, nba: 93.8% | 50/0/0 | 0 | 50 | 58,014 | 179.6s | +6.0 (3/0, p=0.25) |

**Artifact File Locations:**
- Records JSONL: [`results/gemini4_hydrogen_med_dry50.jsonl`](results/gemini4_hydrogen_med_dry50.jsonl)
- Summary JSON: [`results/gemini4_hydrogen_med_dry50_summary.json`](results/gemini4_hydrogen_med_dry50_summary.json)
<!-- RUN:gemini4_hydrogen_med_dry50:END -->

<!-- RUN:gemini4_hydrogen_med_heldout_ta50:START -->
<!-- META:{"tag": "gemini4_hydrogen_med_heldout_ta50", "status": "COMPLETED (50/50)", "commit": "78e87cd", "questions": "50/50", "baseline_ex": "94.0%", "full_ex": "98.0%", "gain": "+4.0 (p=0.5)", "models": "gemini-4-hydrogen", "summary_link": "[gemini4_hydrogen_med_heldout_ta50_summary.json](results/gemini4_hydrogen_med_heldout_ta50_summary.json)"} -->
### Run: `gemini4_hydrogen_med_heldout_ta50`

- **Status:** `COMPLETED` (50 / 50 complete questions)
- **Last Updated (UTC):** `2026-12-02T21:21:24Z`
- **Git Commit:** `78e87cd`
- **Setup:** domains=`terrorist_attack`, sample=`50`, seed=`42`, arms=`baseline,full`, workers=`4`, temperature=`0`, thinking=`off`, reasoning_effort=`medium`
- **Notes:** Held-out: 50 terrorist_attack questions from CypherBench train.json (domain not in the 844 test set, never used for tuning)

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions train.json --graphs graphs/ --domains terrorist_attack --n 50 --base-url https://generativelanguage.googleapis.com/v1beta/openai --model gemini-4-hydrogen --workers 4 --reasoning-effort medium --tag gemini4_hydrogen_med_heldout_ta50
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-4-hydrogen` | 100 |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **94.0%** | 94.0% | terrorist_attack: 94.0% | 49/1/0 | 0 | 50 | 18,401 | 286.3s | — |
| `full` | **98.0%** | 98.0% | terrorist_attack: 98.0% | 49/1/0 | 1 | 51 | 36,719 | 229.9s | +4.0 (2/0, p=0.5) |

**Artifact File Locations:**
- Records JSONL: [`results/gemini4_hydrogen_med_heldout_ta50.jsonl`](results/gemini4_hydrogen_med_heldout_ta50.jsonl)
- Summary JSON: [`results/gemini4_hydrogen_med_heldout_ta50_summary.json`](results/gemini4_hydrogen_med_heldout_ta50_summary.json)
<!-- RUN:gemini4_hydrogen_med_heldout_ta50:END -->

<!-- RUN:qwen38_27b_heldout_ta50:START -->
<!-- META:{"tag": "qwen38_27b_heldout_ta50", "status": "COMPLETED (50/50)", "commit": "13ca0c8", "questions": "50/50", "baseline_ex": "78.0%", "full_ex": "98.0%", "gain": "+20.0 (p=0.00195)", "models": "unsloth/Qwen3.8-27B-GGUF:Q4_K_XL", "summary_link": "[qwen38_27b_heldout_ta50_summary.json](results/qwen38_27b_heldout_ta50_summary.json)"} -->
### Run: `qwen38_27b_heldout_ta50`

- **Status:** `COMPLETED` (50 / 50 complete questions)
- **Last Updated (UTC):** `2026-12-03T00:38:55Z`
- **Git Commit:** `13ca0c8`
- **Setup:** domains=`terrorist_attack`, sample=`50`, seed=`42`, arms=`baseline,full`, workers=`2`, temperature=`0`, thinking=`off`
- **Notes:** Held-out: same 50 terrorist_attack questions from CypherBench train.json as gemini4_hydrogen_med_heldout_ta50 (domain not in the 844 test set, never used for tuning). Local llama.cpp, Qwen3.8-27B UD-Q4_K_XL, thinking off.

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions train.json --graphs graphs/ --domains terrorist_attack --n 50 --base-url http://127.0.0.1:9931/v1 --model unsloth/Qwen3.8-27B-GGUF:Q4_K_XL --workers 2 --tag qwen38_27b_heldout_ta50
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `http://127.0.0.1:9931/v1` | `unsloth/Qwen3.8-27B-GGUF:Q4_K_XL` | 100 |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **78.0%** | 78.0% | terrorist_attack: 78.0% | 44/5/1 | 0 | 50 | 16,814 | 1822.2s | — |
| `full` | **98.0%** | 98.0% | terrorist_attack: 98.0% | 50/0/0 | 1 | 51 | 35,323 | 2425.4s | +20.0 (10/0, p=0.00195) |

**Artifact File Locations:**
- Records JSONL: [`results/qwen38_27b_heldout_ta50.jsonl`](results/qwen38_27b_heldout_ta50.jsonl)
- Summary JSON: [`results/qwen38_27b_heldout_ta50_summary.json`](results/qwen38_27b_heldout_ta50_summary.json)
<!-- RUN:qwen38_27b_heldout_ta50:END -->

<!-- RUN:k2horizon37b_heldout_ta50:START -->
<!-- META:{"tag": "k2horizon37b_heldout_ta50", "status": "COMPLETED (50/50)", "commit": "1e7e4e0", "questions": "50/50", "baseline_ex": "54.0%", "full_ex": "70.0%", "gain": "+16.0 (p=0.0574)", "models": "IFM/K2-Horizon-3.7B-GGUF:Q4_K_M", "summary_link": "[k2horizon37b_heldout_ta50_summary.json](results/k2horizon37b_heldout_ta50_summary.json)"} -->
### Run: `k2horizon37b_heldout_ta50`

- **Status:** `COMPLETED` (50 / 50 complete questions)
- **Last Updated (UTC):** `2026-12-03T22:03:50Z`
- **Git Commit:** `1e7e4e0`
- **Setup:** domains=`terrorist_attack`, sample=`50`, seed=`42`, arms=`baseline,full`, workers=`4`, temperature=`0`, thinking=`off`, max_tokens=`1024`
- **Notes:** Held-out: same 50 terrorist_attack questions as gemini4_hydrogen_med_heldout_ta50 and qwen38_27b_heldout_ta50. Weak-model check: K2-Horizon 3.7B Q4_K_M on local llama.cpp, thinking off, max_tokens 1024 to cap repetition loops. 5 answers (2 baseline, 3 full) looped to the token cap; rerunning them with DRY or temperature 0.6 + repeat_penalty 1.1 broke most loops but none became correct, and all 5 questions are wrong in both arms, so they do not change the comparison (excluding them: 60.0% -> 77.8%). The repair loop rarely helps this model: 13 repaired, 2 correct.

**Reproduce / Resume Command:**
```bash
python scripts/eval_cypherbench.py --questions train.json --graphs graphs/ --domains terrorist_attack --n 50 --base-url http://127.0.0.1:8091/v1 --model IFM/K2-Horizon-3.7B-GGUF:Q4_K_M --workers 4 --max-tokens 1024 --tag k2horizon37b_heldout_ta50
```

**LLM Endpoints:**

| Endpoint URL | Model ID | Recorded Calls |
|---|---|---:|
| `http://127.0.0.1:8091/v1` | `IFM/K2-Horizon-3.7B-GGUF:Q4_K_M` | 100 |

**Results:**

| Arm | EX (Strict) | EX (Lenient) | Per-Domain EX | Status (`ok`/`empty`/`err`) | Repaired | LLM Calls | Prompt Tokens | LLM Time | vs. Baseline |
|---|---:|---:|---|---|---:|---:|---:|---:|---|
| `baseline` | **54.0%** | 60.0% | terrorist_attack: 54.0% | 35/9/6 | 0 | 50 | 15,684 | 529.3s | — |
| `full` | **70.0%** | 74.0% | terrorist_attack: 70.0% | 41/4/5 | 13 | 70 | 53,945 | 1477.0s | +16.0 (11/3, p=0.0574) |

**Artifact File Locations:**
- Records JSONL: [`results/k2horizon37b_heldout_ta50.jsonl`](results/k2horizon37b_heldout_ta50.jsonl)
- Summary JSON: [`results/k2horizon37b_heldout_ta50_summary.json`](results/k2horizon37b_heldout_ta50_summary.json)
<!-- RUN:k2horizon37b_heldout_ta50:END -->
