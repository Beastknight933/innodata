# ForgeBench — Final Testing and Certification Audit

**Audit Date:** 2026-12-04  
**Repository:** `https://github.com/Beastknight933/innodata` (`forgebench_backend/`)  
**Current Branch:** `main` (`origin/main`)  
**Previous Commit:** `3bb952e` (following initial `e6ba9da`)  
**Verdict:** **PARTIALLY COMPLETE**

---

## 1. Executive summary

- **Original state (`e6ba9da` -> `3bb952e`):** Stage 1 (`artifacts/profile.json`, 2,434 Linux-passing `pass_to_pass` tests) and the 7-stage factory implementation existed, but `.venv/` pointed to another contributor's machine, no LLM credentials/Docker/WSL2 were available, Stage 3 still failed lint on `group-default-callback`, and Stage 4 had only a single `--attempts 1` probe on `regex-param-type`.
- **Completed implementation & pipeline execution:**
  - Verified clean Python `3.12.10` `.venv` and `artifacts/venv`, editable `forgebench==0.1.0`, and `harbor==0.25.0`.
  - Resolved the remaining Stage 3 `group-default-callback` linter failure via non-zero retry temperature and offending-block feedback in `factory/specifier.py`, achieving **5/5 passing Stage 3 specifications**.
  - Fixed two additional defects uncovered during live Stage 4 synthesis: transient mid-stream `APIError` disconnect retries in `factory/llm.py`, and increasing `_read_target_files` `cap` from `90,000` to `180,000` chars in `factory/synthesizer.py` so `src/click/core.py` (149,005 chars) is never truncated.
  - Executed Stage 4 (`synthesize --attempts 1`) across all five selected tasks using the live OpenRouter free model (`openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`) and verified `forgebench --repo click-base report`.
  - Expanded the automated test suite to **53 runnable passing tests** (plus 4 `FORGEBENCH_CLICK_REPO`-gated tests) with zero post-final-edit failures.
- **Final result:** Implementation, defect fixes, 5/5 Stage 3 specs, and offline/local automated tests are verified and complete. Stages 4–7 on the main Linux-profiled workspace (`forgebench_backend/`) cannot pass or certify end-to-end on this Windows host because Stage 4 `solution_no_regression` requires Linux/WSL2 for 111 POSIX-only tests in `artifacts/profile.json`, and Docker Engine / WSL2 are unavailable for Harbor container execution.

---

## 2. Repository and environment

- **Branch:** `main` (tracking `origin/main`)
- **Commit prior to this audit delivery:** `3bb952e8e117830b1c005a892ab4b2ee52344573` (base prior to all work: `e6ba9da845aa020b00085639a0bdb19b4df3939ac`)
- **Operating System:** Windows 11 (`Windows-11-10.0.26200-SP0`)
- **Python version:** `3.12.10`
- **Core dependency versions:**
  - `forgebench`: `0.1.0` (editable install)
  - `pydantic`: `2.14.4`
  - `pytest`: `9.2.0` (`.venv`), `8.4.1` (`artifacts/venv` for Click)
  - `pytest-json-report`: `1.5.0`
  - `json-repair`: `0.64.10`
  - `python-dotenv`: `1.2.4`
  - `tomli-w`: `1.2.0`
  - `git`: `2.56.0.windows.2`
  - `bash` (Git Bash): `C:\Program Files\Git\bin\bash.exe`
- **LiteLLM version:** `1.80.0` (pure-Python wheel installed in `.venv`; `litellm==1.112.1` failed on Windows Smart App Control blocking `rust_bridge/_native.pyd`)
- **OpenRouter model:** `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` (free tier)
- **Harbor version:** `0.25.0` (`harbor lint` operational)
- **Docker status:** Unavailable (`docker` CLI and Docker Desktop Engine not installed)
- **WSL2 status:** Unavailable (`wsl -l -v` reports WSL is not installed)
- **Relevant safe configuration:** `LITELLM_LOCAL_MODEL_COST_MAP=True`, `FORGEBENCH_MODEL=openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`, `click-base` pinned at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (`core.autocrlf=false`, `core.eol=lf`). No credentials are stored in source, logs, or reports.

---

## 3. Original blockers

| Blocker | Initial State | Current Resolution Status |
| :--- | :--- | :--- |
| **LLM API Credentials** | `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` unset. | **Resolved for OpenRouter free tier.** Local `Openrouter APIKEY.txt` (git-ignored) used via in-process `OPENROUTER_API_KEY` with `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` (replacing retired `qwen/qwen3-coder:free` 404). `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` remain unset. |
| **Broken Contributor `.venv`** | `.venv/` and `artifacts/venv/` pointed to missing `C:\Program Files\Python312\python.exe`. | **Resolved.** Recreated both virtual environments with local Python `3.12.10` and pure-Python `litellm==1.80.0`. |
| **Stage 3 `group-default-callback` Lint** | Failed `lint_instruction` (`fenced code block contains an implemented body / raise / assert`). | **Resolved.** Retry temperature `0.3` + offending fenced-block feedback produced a clean, lint-passing specification. |
| **Docker Engine** | `docker info` failed. | **Unresolved (External Environment Prerequisite).** Docker is not installed on this host. |
| **WSL2 Ubuntu** | WSL2 unavailable / unconfigured. | **Unresolved (External Environment Prerequisite).** WSL2 is not installed on this host. |
| **Linux vs Windows `profile.json`** | `artifacts/profile.json` holds 2,434 Linux-passing P2P tests. | **Unresolved on native Windows.** Click skips 111 POSIX tests on Windows, blocking Stage 4 `solution_no_regression` against the preserved Linux profile. |

---

## 4. Implementation changes

| File | Change Summary |
| :--- | :--- |
| `.gitignore` | Added `*APIKEY*` to ensure `Openrouter APIKEY.txt` is never committed. |
| `forgebench_backend/.gitignore` | Added `artifacts/candidates/*/runs/` to exclude multi-megabyte raw `pytest-json-report` files from failed attempts. |
| `forgebench_backend/factory/schemas.py` | Guarded `compute_reward()` against non-dict payloads/entries; normalized `\r\n` -> `\n` on `TimeoutExpired` in `run()`. |
| `forgebench_backend/factory/llm.py` | Used `find_dotenv(usecwd=True)` in `_load_dotenv()`; stripped whitespace in `resolve_model()`; called `resolve_model()` before `import litellm`; guarded empty `resp.choices`; replaced retired `openrouter/qwen/qwen3-coder:free` default with `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`; added transient `APIError` mid-stream disconnect & `500`/`502`/`InternalServerError` retry handling in `_is_transient()`. |
| `forgebench_backend/factory/planner.py` | Fixed `--allow-no-main` handling in `novelty_gate()` when `main_checked=True` and `main_sha is None`. |
| `forgebench_backend/factory/specifier.py` | Allowed `ClassDef` interface stubs with `...` methods and value-less `AnnAssign` in `_code_has_body()`; added `temperature=0.3` and offending fenced-block prose-rewrite hints on retries in `generate_spec()`. |
| `forgebench_backend/factory/synthesizer.py` | Increased `_read_target_files` `cap` from `90_000` to `180_000` chars so full `src/click/core.py` (149,005 chars) is provided without truncation. |
| `forgebench_backend/factory/validator.py` | Added `OSError` guards around `harbor` CLI invocations in `lint_task()` and `harbor_trial()`, and `ValueError` guard for `reward.txt`. |
| `forgebench_backend/tests/test_unit_comprehensive.py` | Added 20 unit, regression, boundary, security, and failure-path tests. |
| `forgebench_backend/tests/test_integration_e2e.py` | Added 7 integration, packaging, Harbor CLI, Bash verifier, and isolated 7-stage E2E tests (including real `click-base`). |

---

## 5. Pipeline stage-by-stage results

- **Setup (`init-repo`)** — **PASS**
  - Purpose: Clone and pin `pallets/click` `8.5.1` (`cf19179...`) with LF config.
  - Command: `forgebench --repo click-base init-repo`
  - Input/Output: GitHub `pallets/click` -> `forgebench_backend/click-base/` @ `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`.
- **Stage 1 (`profile`)** — **PASS (Pre-existing Linux Artifact Validated)**
  - Purpose: Verify pinned SHA/tag, 3x deterministic pytest P2P universe, and AST symbol map.
  - Validation: `load_json(ProfileReport, "artifacts/profile.json")` -> `commit_ok=True`, `tag_peels_to_sha=True`, `deterministic=True`, `p2p_universe=2434`, `flaky_tests=0`, `symbol_map=17 modules`, `exports=65`. Preserved intact.
- **Stage 2 (`plan`)** — **PASS**
  - Purpose: Propose features across 5 Click axes and filter via novelty gate (`symbol_collision`, `git_history`, `upstream_main`, `changelog`, `shape`).
  - Command: `forgebench --repo click-base plan`
  - Input/Output: `artifacts/profile.json`, `click-base/` -> [plan.json](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/artifacts/plan.json).
  - Result: 10 proposals (`1` round), 9 passed novelty gate (`help-formatter-write-table` rejected), 5 selected (`regex-param-type`, `option-depends-on`, `command-help-epilog`, `group-default-callback`, `cli-runner-capture-prompts`).
- **Stage 3 (`specify`)** — **PASS (5/5)**
  - Purpose: Expand each blueprint into `instruction.md` + `TaskSpec` and pass `lint_instruction`.
  - Command: `forgebench --repo click-base specify` (plus `--task group-default-callback` after retry fix).
  - Input/Output: `artifacts/plan.json`, `artifacts/profile.json` -> 5 JSON specs in `forgebench_backend/artifacts/specs/`.
  - Result: All 5 specs valid against `TaskSpec` and `lint.passed == True` with `violations == []`.
- **Stage 4 (`synthesize`)** — **FAILED / BLOCKED ON WINDOWS**
  - Purpose: Synthesize `EditSet` + feature tests, generate LF patch, pass local gate chain + spec audit, and save `candidate.json`.
  - Commands: `forgebench --repo click-base synthesize --task <id> --attempts 1` for all 5 tasks.
  - Result: All 5 tasks failed on attempt 1 (`command-help-epilog` at `nop_all_fail`; `regex-param-type`, `option-depends-on`, `group-default-callback`, `cli-runner-capture-prompts` at `solution_f2p_pass`). Even when `solution_f2p_pass` succeeds, `solution_no_regression` blocks on native Windows because 111 of the 2,434 Linux `p2p_universe` tests in `artifacts/profile.json` skip/do not pass on Windows. No candidates saved in `artifacts/candidates/`.
  - Evidence: [llm_calls.jsonl](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/evidence/llm_calls.jsonl), [timings.jsonl](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/evidence/timings.jsonl), `evidence/llm_traces/`.
- **Stage 5 (`package`)** — **NOT RUN (Main Workspace)** / **VERIFIED IN ISOLATED E2E**
  - Purpose: Generate Harbor 0.25 task directories (`tasks/<id>/`).
  - Status: Not run on main workspace because Stage 4 produced 0 candidates against the Linux profile on Windows. Packager + `harbor lint` verified in isolated E2E tests.
- **Stage 6 (`validate`)** — **BLOCKED (Docker & WSL2 Unavailable)**
  - Purpose: `harbor lint`, `harbor run -a nop` (`0.0`), `harbor run -a oracle` (`1.0`), self-healing loop.
  - Status: Docker Engine and WSL2 are not installed on this Windows host. Non-Docker validation (`harbor lint`, `local_trial`, self-healing loop) verified in isolated E2E tests.
- **Stage 7 (`mutate` & `report`)** — **PARTIAL (`mutate` NOT RUN on Main Workspace; `report` PASS)**
  - Command: `forgebench --repo click-base report`
  - Output: [summary.json](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/evidence/summary.json) and [EVIDENCE.md](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/evidence/EVIDENCE.md) (`certified: []`, `tasks: []`, `llm.calls: 46`, `prompt_tokens: 210300`, `completion_tokens: 107385`, `latency_s: 2967.8`, `failed_calls: 1`).

---

## 6. Five-task verification

| Task | Specification | Candidate | Harbor lint | Benchmark execution | Result |
|---|---|---|---|---|---|
| `regex-param-type` | PASS (`lint=True`, 3,316 chars) | FAIL attempt 1 (`solution_f2p_pass`: 2/13 failed; Windows also skips 111 Linux P2P) | NOT RUN | BLOCKED (No Docker/WSL2) | **Stage 3 PASS / Stage 4 FAIL** |
| `option-depends-on` | PASS (`lint=True`, 2,132 chars) | FAIL attempt 1 (post-fix run passed up to `nop_all_fail`, failed `solution_f2p_pass`) | NOT RUN | BLOCKED (No Docker/WSL2) | **Stage 3 PASS / Stage 4 FAIL** |
| `command-help-epilog` | PASS (`lint=True`, 2,767 chars) | FAIL attempt 1 (`nop_all_fail`: 1 test passed on unmodified Click) | NOT RUN | BLOCKED (No Docker/WSL2) | **Stage 3 PASS / Stage 4 FAIL** |
| `group-default-callback` | PASS (`lint=True`, 2,122 chars) | FAIL attempt 1 (`solution_f2p_pass`: `test_default_callback_click_exception_handled`) | NOT RUN | BLOCKED (No Docker/WSL2) | **Stage 3 PASS / Stage 4 FAIL** |
| `cli-runner-capture-prompts` | PASS (`lint=True`, 3,524 chars) | FAIL attempt 1 (`solution_f2p_pass`: 2 tests failed) | NOT RUN | BLOCKED (No Docker/WSL2) | **Stage 3 PASS / Stage 4 FAIL** |

---

## 7. Complete testing inventory

All post-final-edit tests ran inside `forgebench_backend/` using `.venv\Scripts\python.exe`:

- **Compile & Syntax Check:** `.venv\Scripts\python.exe -m compileall -q factory tests` (exit `0`).
- **Full Post-Edit Suite:** `.venv\Scripts\python.exe -m pytest tests/ -v` (**53 passed, 4 skipped in 113.63s**).
- **Existing Offline & Regression Suite (`tests/test_factory.py`):** `.venv\Scripts\python.exe -m pytest tests/test_factory.py -q` (**26 passed, 4 skipped in 1.33s**).
  - Pre-final-edit `FORGEBENCH_CLICK_REPO=click-base` run of the 4 gated integration tests: **2 passed (`test_gate_rejects_bad_solution`, `test_gate_rejects_test_that_passes_on_nop`), 2 failed (`solution_no_regression` on 111 Windows-skipped Linux tests)**.
- **Unit, Regression, Security & Failure-Path Suite (`tests/test_unit_comprehensive.py`):** `.venv\Scripts\python.exe -m pytest tests/test_unit_comprehensive.py -q` (**20 passed in 2.06s**).
- **Integration, Packaging, Harbor CLI, Bash & Isolated E2E Suite (`tests/test_integration_e2e.py`):** `.venv\Scripts\python.exe -m pytest tests/test_integration_e2e.py -q` (**7 passed in 138.98s**).
- **Artifact & Secret Scan:** Programmatic Pydantic validation of `profile.json`, `plan.json`, and all 5 `specs/*.json`, plus regex secret scan across `factory/`, `tests/`, `artifacts/`, and `evidence/`.

---

## 8. Quantitative test results

The 57 collected tests across the three disjoint test files (`test_factory.py` = 30, `test_unit_comprehensive.py` = 20, `test_integration_e2e.py` = 7) map 1-to-1 to the disjoint rows below (no double-counting across categories):

| Category | Executed | Passed | Failed | Skipped | Blocked |
|---|---:|---:|---:|---:|---:|
| Unit (`test_unit_comprehensive.py` pure unit + serialization + CLI) | 9 | 9 | 0 | 0 | 0 |
| Integration (`test_integration_e2e.py` Harbor lint, Bash, repair loop) | 3 | 3 | 0 | 0 | 0 |
| E2E (`test_integration_e2e.py` isolated 7-stage & real Click local E2E) | 2 | 2 | 0 | 0 | 0 |
| Regression (`test_factory.py` offline 26 + 3 regression tests in `test_unit_comprehensive.py`) | 29 | 29 | 0 | 4 | 0 |
| Failure-path (`test_unit_comprehensive.py` provider, JSON, Harbor/Docker/mutator/reporter faults) | 7 | 7 | 0 | 0 | 0 |
| Security (`test_resolve_model_reads_dotenv...` + `test_gitignore_excludes...`) | 2 | 2 | 0 | 0 | 0 |
| Packaging (`test_cli_entrypoint_and_report_from_external_cwd`) | 1 | 1 | 0 | 0 | 0 |
| Pipeline (Live `forgebench --repo click-base` Stages 1–7) | 5 | 3 | 1 | 0 | 3 |

*(Row sums of automated pytest rows: `9+3+2+29+7+2+1 = 53` passed, `4` skipped (`FORGEBENCH_CLICK_REPO`-gated in `test_factory.py`). Note: `Pipeline` executed `init-repo`, Stage 1 validation, Stage 2 `plan`, Stage 3 `specify`, Stage 4 `synthesize` attempts, and `report`; Stages 4 `solution_no_regression`, 5, 6, and 7 `mutate` on the main Linux-profiled workspace are blocked by Windows POSIX skips and missing Docker/WSL2.)*

---

## 9. Artifact validation

| Artifact | Status | Validation & Measured Counts |
|---|---|---|
| `forgebench_backend/artifacts/profile.json` | Valid | `ProfileReport` schema valid; `2,434` P2P, `0` flaky, `cf19179`, `17` modules, `65` exports. |
| `forgebench_backend/artifacts/plan.json` | Valid | `Plan` schema valid; `10` proposals, `9` passed novelty gate, `5` selected across all 5 axes, `main_head=08b803cf...`. |
| `forgebench_backend/artifacts/specs/` | Valid (5/5) | All 5 `TaskSpec` JSONs schema-valid and `lint.passed == True` (`violations == []`). |
| `forgebench_backend/artifacts/candidates/` | Empty (`.gitkeep`) | `0` saved candidates (all 5 tasks failed Stage 4 attempt 1; incomplete `runs/` cleaned up). |
| `forgebench_backend/tasks/` | Empty (`.gitkeep`) | `0` packaged Harbor tasks on main workspace. |
| `forgebench_backend/evidence/summary.json` | Valid | `certified: []`, `tasks: []`, `llm.calls: 46` (`210,300` prompt / `107,385` completion tokens, `2,967.8s`), `stage_seconds: {"2-plan": 119.81, "3-specify": 1202.19, "4-synthesize": 2174.54}`. |

---

## 10. Defects discovered and fixed

1. **`.env` discovery ignored CWD (`factory/llm.py`):** Fixed via `find_dotenv(usecwd=True)`. Regression test: `test_resolve_model_reads_dotenv_without_overriding_env`.
2. **Missing credentials masked by `litellm` import & Windows Smart App Control (`factory/llm.py`):** Moved `resolve_model()` before `import litellm`, stripped whitespace, guarded empty `resp.choices`, and switched `.venv` to pure-Python `litellm==1.80.0`. Regression tests: `test_resolve_model_precedence_whitespace_and_missing_key`, `test_llm_retries_validation_error_and_handles_empty_choices`.
3. **Retired OpenRouter `:free` default (`factory/llm.py`):** Replaced `openrouter/qwen/qwen3-coder:free` (HTTP `404`) with `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`.
4. **Transient mid-stream `APIError` not retried (`factory/llm.py`):** Added `InternalServerError`, `500`/`502`, and chunked-disconnect message matching in `_is_transient()`. Regression test: `test_llm_transient_stream_disconnect_retries`.
5. **`--allow-no-main` broken in novelty gate (`factory/planner.py`):** Fixed `main_sha is None` with `main_checked=True` failing closed. Regression tests: `test_end_to_end_pipeline_stages_1_to_7_isolated`, `test_planner_novelty_gate_all_failure_modes`.
6. **Class stubs rejected in specification linter (`factory/specifier.py`):** Allowed `...` methods and value-less `AnnAssign` inside `ClassDef` in `_code_has_body()`, plus `temperature=0.3` and offending-block retry hints in `generate_spec()`. Regression test: `test_specifier_length_crlf_dunder_and_coined_private_identifier`.
7. **`src/click/core.py` truncated at 90k chars (`factory/synthesizer.py`):** Raised `_read_target_files` `cap` to `180_000` chars so `149,005`-char `core.py` is complete. Regression test: `test_synthesizer_compile_changed_and_make_patch_rejects_cr`.
8. **Unhandled `OSError` / invalid `reward.txt` (`factory/validator.py`) & malformed `compute_reward` input (`factory/schemas.py`):** Added defensive guards. Regression tests: `test_compute_reward_boundary_and_malformed_inputs`, `test_validator_failure_paths_unavailable_harbor_docker_and_corrupt_reward`.

---

## 11. Remaining limitations

- **External Environment Blockers:**
  - Docker CLI and Docker Desktop Engine are not installed (blocks Stage 6/7 Harbor container certification).
  - WSL2 is not installed (blocks Linux container execution and Linux `p2p_universe` runs).
  - Native Windows skips 111 of the 2,434 Linux `pass_to_pass` tests in `artifacts/profile.json`, blocking Stage 4 `solution_no_regression` on native Windows.
  - `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` are unset; only a free-tier OpenRouter key was present.
- **Model-Quality Limitation Observed:** With `--attempts 1` on the free-tier `nemotron-3-ultra-550b-a55b:free` model, all 5 tasks failed Stage 4 on attempt 1 (`nop_all_fail` or `solution_f2p_pass`). Running `forgebench --repo click-base run-all` in WSL2/Linux with Docker and `gemini/gemini-3-flash-preview` (or `--attempts 3`) is required to complete Stages 4–7.

---

## 12. Security and Git review

- **Credential handling:** `Openrouter APIKEY.txt` was read solely in-process into `$env:OPENROUTER_API_KEY` and never written to code, logs, traces, or reports.
- **Secret scan:** Confirmed zero real keys in `factory/`, `tests/`, `artifacts/`, and `evidence/` (only dummy test token `sk-ant-never-log-me` in `test_unit_comprehensive.py` asserting non-logging).
- **`.gitignore` protection:** Excludes `*APIKEY*`, `.env`, `.env.*`, `.venv/`, `artifacts/venv/`, `artifacts/sandbox/`, `artifacts/candidates/*/runs/`, `evidence/jobs/`, `click-base/`, and `__pycache__/`.

---

## 13. Final certification verdict

**Verdict:** **`PARTIALLY COMPLETE`**

The ForgeBench factory implementation, bug fixes, 5/5 Stage 3 specifications, and 53 passing automated tests (including real-Click isolated E2E and `harbor lint`) are complete and verified. Full pipeline artifact generation (Stages 4–7) and Harbor/Docker certification remain incomplete because Docker Engine and WSL2 are unavailable on this host, native Windows skips 111 Linux-only `pass_to_pass` tests, and Stage 4 tasks failed attempt 1 on the free-tier model.

---

## 14. Reproduction instructions

```bash
# On Linux or WSL2 Ubuntu with Docker Engine running:
cd forgebench_backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

export GEMINI_API_KEY="YOUR_ACTUAL_API_KEY"          # or OPENROUTER_API_KEY / ANTHROPIC_API_KEY
export FORGEBENCH_MODEL="gemini/gemini-3-flash-preview"
export LITELLM_LOCAL_MODEL_COST_MAP=True

forgebench --repo click-base init-repo
forgebench --repo click-base run-all
pytest tests/ -v
FORGEBENCH_CLICK_REPO=click-base pytest tests/ -v
```

---

## 15. Final delivery

- **Branch:** `main` (`origin/main`)
- **Pre-audit commit:** `3bb952e8e117830b1c005a892ab4b2ee52344573` (final delivery commit hash and push status reported after commit & push).
- **Remaining External Actions:** Install WSL2 Ubuntu + Docker Engine, configure `GEMINI_API_KEY` (or run Stage 4+ on Linux with `--attempts 3`), and execute `forgebench --repo click-base run-all` for full container certification.
