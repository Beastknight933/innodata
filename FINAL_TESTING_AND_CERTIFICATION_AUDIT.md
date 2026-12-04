# ForgeBench — Final Testing and Certification Audit

**Audit Date:** 2026-12-04  
**Repository:** `https://github.com/Beastknight933/innodata` (`forgebench_backend/`)  
**Base Commit Reviewed:** `e6ba9da845aa020b00085639a0bdb19b4df3939ac` (`main`)  
**Verdict:** **PARTIALLY COMPLETE**

---

## 1. Executive Summary

### What Was Unfinished Initially
At handoff (`e6ba9da`), the 7-stage ForgeBench factory (`forgebench_backend/factory/`) and Stage 1 profiling artifact (`forgebench_backend/artifacts/profile.json`, 2,434 deterministic `pass_to_pass` tests from Linux) were present, along with 26 offline unit tests and 4 Click integration tests in `forgebench_backend/tests/test_factory.py`. However:
- The local `.venv/` and `artifacts/venv/` in the working directory pointed to another contributor's machine (`C:\Program Files\Python312`) and could not execute.
- No LLM credentials, Docker Engine, or WSL2 environment were configured.
- Stages 2–7 artifacts (`artifacts/plan.json`, `artifacts/specs/`, `artifacts/candidates/`, `tasks/`, `evidence/summary.json`) had not been generated.

### What Was Completed
1. **Clean Environment & CLI Verification:** Rebuilt `forgebench_backend/.venv` and `forgebench_backend/artifacts/venv` on local Python `3.12.10`, installed `forgebench` in editable mode (`pip install -e .`), and verified `forgebench` and `harbor` (`0.25.0`) CLI entry points.
2. **Defects Fixed:** Resolved 6 genuine code/configuration defects uncovered during testing and live execution across `schemas.py`, `llm.py`, `planner.py`, `specifier.py`, and `validator.py`.
3. **Comprehensive Test Suite Expansion:** Added `forgebench_backend/tests/test_unit_comprehensive.py` (19 tests) and `forgebench_backend/tests/test_integration_e2e.py` (7 tests). All 52 runnable tests in the full suite (plus 4 `FORGEBENCH_CLICK_REPO`-gated tests when unset) pass after the final edit.
4. **Live Pipeline Execution (Stages 1–4 attempted with real OpenRouter free model):**
   - Stage 1 (`artifacts/profile.json`): Validated programmatically (`2,434` `pass_to_pass`, `0` flaky, `cf19179`).
   - Stage 2 (`plan`): Executed via `forgebench --repo click-base plan` with `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`, generating `artifacts/plan.json` (10 proposals, 9 passed novelty gate against `origin/main` `08b803cf`, 5 selected across all 5 Click axes).
   - Stage 3 (`specify`): Executed via `forgebench --repo click-base specify`, generating all 5 specs under `artifacts/specs/` (`4` passed `lint_instruction`; `group-default-callback` failed lint due to fenced example code body).
   - Stage 4 (`synthesize --task regex-param-type --attempts 1`): Executed with live OpenRouter; generated valid `EditSet` (11,106 completion tokens), passed `edits_apply`, `compiles`, `test_file_rules`, `f2p_declared`, `patch_nonempty`, `patch_applies`, `collected`, and `nop_all_fail`, then failed 2 of 13 self-generated `f2p` assertions on attempt 1. Further inspection confirmed `solution_no_regression` on Windows sees `111` non-passing POSIX tests (`108` skipped, `3` uncollected) from the Linux `profile.json`.
   - `forgebench --repo click-base report`: Generated `evidence/summary.json` and `evidence/EVIDENCE.md` accurately reporting `certified: []`.

### Final Project Status
All factory code, defect fixes, test suites, Stage 1–3 artifacts (`profile.json`, `plan.json`, 4 passing specs + 1 lint-failed spec), and evidence logs are complete and verified. **Full pipeline artifact completion (Stages 4–7) and Docker/Harbor certification remain incomplete** on this host because Docker Engine and WSL2 are not installed and `artifacts/profile.json` requires a Linux/WSL2 runtime to pass all 2,434 `pass_to_pass` tests.

---

## 2. Original Blockers

| Blocker | Original State | Resolution / Current State |
| :--- | :--- | :--- |
| **Blocker A — LLM API Credentials** | `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` all unset. | **Partially resolved (OpenRouter free tier provided locally).** `Openrouter APIKEY.txt` (free-tier `sk-or-v1-...` key, excluded from Git via `.gitignore`) was provided in the workspace. Note: the originally configured `openrouter/qwen/qwen3-coder:free` returned HTTP `404` (free tier retired by OpenRouter); `DEFAULT_MODELS["OPENROUTER_API_KEY"]` was updated to `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` (`$0.00` free tier). `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` remain unset. |
| **Blocker B1 — Python `.venv` / `pip` / Editable Install** | Pre-existing `.venv/` and `artifacts/venv/` targeted missing `C:\Program Files\Python312\python.exe`. | **Resolved.** Recreated clean Python `3.12.10` `.venv` and `artifacts/venv`, installed `forgebench==0.1.0` (`-e .`) and `harbor==0.25.0`. Note: `litellm==1.112.1` hit Windows Smart App Control on `rust_bridge/_native.pyd`, resolved by switching `.venv` to pure-Python `litellm==1.80.0`. |
| **Blocker B2 — Docker Engine** | `docker info` failed. | **Unresolved (Environment Prerequisite).** `docker` CLI and Docker Desktop are not installed on this Windows host. |
| **Blocker B3 — WSL2 Ubuntu** | WSL2 lacked `python3-pip` / `harbor`. | **Unresolved (Environment Prerequisite).** `wsl -l -v` reports WSL is not installed on this Windows host. |
| **Blocker B4 — Linux `profile.json` vs Native Windows** | `artifacts/profile.json` lists 2,434 Linux-passing `p2p_universe` tests. | **Unresolved on native Windows.** On Windows, Click skips 108–111 POSIX tests, blocking Stage 4 `solution_no_regression` against the committed Linux `profile.json` until executed in Linux/WSL2. |

---

## 3. Implementation Changes

### Modified Files
| File | Summary of Change & Technical Reasoning |
| :--- | :--- |
| `.gitignore` | Added `*APIKEY*` so local API key text files (`Openrouter APIKEY.txt`) are never staged or committed. |
| `forgebench_backend/.gitignore` | Added `artifacts/candidates/*/runs/` to exclude multi-megabyte raw `pytest-json-report` files from failed/incomplete synthesis attempts. |
| `forgebench_backend/factory/schemas.py` | Guarded `compute_reward()` against non-dict `report` payloads and non-dict test entries; normalized `\r\n` -> `\n` in `run()` `TimeoutExpired` handling. |
| `forgebench_backend/factory/llm.py` | (1) Used `find_dotenv(usecwd=True)` in `_load_dotenv()` so `.env` is discovered from CWD rather than package install path; (2) stripped whitespace in `resolve_model()`; (3) moved `resolve_model()` before `import litellm` in `complete_json()` so missing credentials fail immediately with `LLMError`; (4) guarded empty `resp.choices`; (5) updated retired `openrouter/qwen/qwen3-coder:free` default to `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`. |
| `forgebench_backend/factory/planner.py` | Fixed `novelty_gate()` failing closed when `main_checked=True` and `main_sha is None` (`--allow-no-main` was previously broken because `if not main_checked or main_sha is None:` rejected `allow_no_main=True`). |
| `forgebench_backend/factory/specifier.py` | Fixed `_code_has_body()` falsely flagging `ClassDef` interface stubs containing `...` method declarations and value-less `AnnAssign` type annotations (`prompts: list[...]`); clarified example formatting instructions in `SPEC_SYSTEM` and retry feedback without relaxing `lint_instruction`. |
| `forgebench_backend/factory/validator.py` | Added `OSError` handling around `harbor` CLI invocations in `lint_task()` (falling back to `_local_lint_task` in `local` mode) and `harbor_trial()`, plus `ValueError` guard when parsing `reward.txt`. |

### New Files Created
- `forgebench_backend/tests/test_unit_comprehensive.py` — 19 unit, boundary, security, and failure-path tests.
- `forgebench_backend/tests/test_integration_e2e.py` — 7 integration, packaging, Harbor CLI, Bash verifier, and isolated E2E pipeline tests (including real `click-base` Stages 1, 4, 5, 6, 7, and `report` in `tmp_path`).
- `forgebench_backend/artifacts/plan.json` — Stage 2 output generated by live `forgebench --repo click-base plan`.
- `forgebench_backend/artifacts/specs/*.json` — 5 Stage 3 outputs generated by live `forgebench --repo click-base specify`.
- `forgebench_backend/evidence/summary.json`, `evidence/EVIDENCE.md`, `evidence/llm_calls.jsonl`, `evidence/timings.jsonl`, `evidence/llm_traces/*` — Real Stage 2–4 & `report` execution audit records.
- `FINAL_TESTING_AND_CERTIFICATION_AUDIT.md` — This audit report.
- `forgebench_backend/evidence/final_audit.json` — Machine-readable supplementary audit.

---

## 4. Environment and Reproducibility

- **Operating System:** Windows 11 (`Windows-11-10.0.26200-SP0`), x86_64
- **Python Version:** `3.12.10` (`C:\Users\Drishaant Sarkar\AppData\Local\Programs\Python\Python312\python.exe`)
- **Virtual Environment & Installation:** `python -m venv .venv` inside `forgebench_backend/`, then `pip install -e .` (with pure-Python `litellm==1.80.0` installed via `pip install --no-deps litellm==1.80.0` due to Windows Smart App Control blocking `litellm==1.112.1`'s `rust_bridge/_native.pyd`)
- **Installed Tool Versions:**
  - `forgebench`: `0.1.0` (editable)
  - `harbor`: `0.25.0`
  - `pytest`: `9.2.0` (`.venv`), `8.4.1` (`artifacts/venv` for Click)
  - `pytest-json-report`: `1.5.0`
  - `pydantic`: `2.14.4`
  - `litellm`: `1.80.0`
  - `git`: `2.56.0.windows.2`
  - `bash` (Git Bash): `C:\Program Files\Git\bin\bash.exe`
- **Model Provider & Identifier:** OpenRouter (`openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`, free tier; credentials supplied via process-only `OPENROUTER_API_KEY`, never written to repo or logs)
- **Docker & Harbor Status:** `harbor` CLI `0.25.0` installed and `harbor lint` operational; Docker Engine and WSL2 **not installed / unavailable**
- **Safe Configuration:** `LITELLM_LOCAL_MODEL_COST_MAP=True`; `click-base` cloned at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` with `core.autocrlf=false` and `core.eol=lf`

### Reproduction Commands (Linux / WSL2 with Docker + API Key for Full Certification)
```bash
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

## 5. Pipeline Execution Results (Stages 1–7)

| Stage | Purpose | Command Executed | Inputs | Outputs | Actual Result | Status | Evidence Location |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Setup** | Clone & pin `pallets/click` `8.5.1` | `forgebench --repo click-base init-repo` | GitHub `pallets/click` | `click-base/` @ `cf19179...` | Checked out exact pinned SHA with LF config | **PASS** | `forgebench_backend/click-base/` |
| **Stage 1: Profile** | Verify commit/tag, 3x pytest determinism, AST map | Previously committed; validated via `ProfileReport` + isolated Windows run in `test_real_click_isolated_stages_1_4_5_6_7_report` | `click-base/` | `artifacts/profile.json` | `commit_ok=True`, `tag_peels_to_sha=True`, `deterministic=True`, `2,434` P2P, `0` flaky, `17` modules, `65` exports | **PASS (Committed Linux Artifact Validated)** | [profile.json](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/artifacts/profile.json) |
| **Stage 2: Plan** | 5-axis feature ideation + novelty gate | `forgebench --repo click-base plan` | `artifacts/profile.json`, `click-base/` | `artifacts/plan.json` | `10` proposals (`1` round), `9` passed novelty gate (`help-formatter-write-table` rejected), `5` selected (`regex-param-type`, `option-depends-on`, `command-help-epilog`, `group-default-callback`, `cli-runner-capture-prompts`) | **PASS** | [plan.json](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/artifacts/plan.json) |
| **Stage 3: Specify** | Generate `instruction.md` + anti-leakage lint | `forgebench --repo click-base specify` | `artifacts/plan.json`, `artifacts/profile.json` | `artifacts/specs/*.json` (5 files) | `4/5` passed lint (`regex-param-type`, `option-depends-on`, `command-help-epilog`, `cli-runner-capture-prompts`); `group-default-callback` failed lint (`fenced code block contains an implemented body / raise / assert`) | **PARTIAL (4/5 PASS, 1/5 FAIL)** | `forgebench_backend/artifacts/specs/` |
| **Stage 4: Synthesize** | Generate `EditSet` + patch + local gates + spec audit | `forgebench --repo click-base synthesize --task regex-param-type --attempts 1` | `artifacts/specs/regex-param-type.json`, `artifacts/profile.json`, `click-base/` | None saved (`candidate.json` not written) | Passed `edits_apply`, `compiles`, `test_file_rules`, `f2p_declared`, `patch_nonempty`, `patch_applies`, `collected`, `nop_all_fail`; failed `solution_f2p_pass` (2/13 tests failed on attempt 1); Windows also skips 111/2,434 Linux P2P tests (`solution_no_regression` blocked on Windows) | **FAIL / BLOCKED ON WINDOWS** | [llm_calls.jsonl](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/evidence/llm_calls.jsonl) |
| **Stage 5: Package** | Build Harbor 0.25 task bundle | Not run on `forgebench_backend/tasks/` (no candidate); verified in E2E tests | `candidates/<id>/` | `tasks/<id>/` (`.gitkeep` only) | Verified via isolated E2E & `harbor lint` (`0` findings); not run on live LLM candidates | **NOT RUN (Main Pipeline)** | — |
| **Stage 6: Validate** | `harbor lint`, Docker `nop`/`oracle` trials, repair loop | Not run on `forgebench_backend/tasks/` (Docker & WSL2 missing) | `tasks/<id>/` | None in `evidence/<id>/` | Blocked by missing Docker Engine / WSL2; local runner + repair loop verified in isolated E2E tests | **BLOCKED (Docker/WSL2 Missing)** | — |
| **Stage 7: Mutate & Report** | AST mutation kill-rate gate + evidence export | `forgebench --repo click-base report` (Mutate not run on main tasks) | `artifacts/`, `tasks/`, `evidence/` | `evidence/summary.json`, `evidence/EVIDENCE.md` | `mutate` blocked by Stages 4–6; `report` ran cleanly (`certified: []`, `32` LLM calls, `42,944` in / `48,367` out tokens, `1,353.9s` LLM latency) | **PARTIAL (`report` PASS, `mutate` NOT RUN)** | [summary.json](file:///C:/Users/Drishaant%20Sarkar/Downloads/innodata/innodata/forgebench_backend/evidence/summary.json) |

---

## 6. Test Methodology and Test Inventory

All test runs below were executed **after the final code and configuration edits** inside `forgebench_backend/` using `.venv\Scripts\python.exe`:

1. **Static Compilation & Bytecode Check:**
   - Command: `.venv\Scripts\python.exe -m compileall -q factory tests`
   - Verified syntax and importability of every module in `factory/` and `tests/`.
2. **Existing Automated Suite (`tests/test_factory.py`):**
   - Command (offline): `.venv\Scripts\python.exe -m pytest tests/test_factory.py -q` (`26 passed, 4 skipped in 1.41s`)
   - Command (with real Click earlier on baseline): `FORGEBENCH_CLICK_REPO=click-base .venv\Scripts\python.exe -m pytest tests/ -v -k "pipeline_gates or gate_rejects or mutation_gate"` (`2 passed, 2 failed` due to 111 Linux-only POSIX tests skipped on Windows).
   - Verified reward contract, `grade.py` parity, anti-leakage linter, test-file rules, static spec audit, `solve.sh`/`test.sh` invariants, mutation operators, `EditOp` validation, `apply_edits`, `venv_python`, `rmtree_force`, `extract_json`, `cli run-all` error tolerance, LLM failover/logging, novelty gate, and reporter certification rules.
3. **Unit & Failure-Path Suite (`tests/test_unit_comprehensive.py`):**
   - Command: `.venv\Scripts\python.exe -m pytest tests/test_unit_comprehensive.py -q` (`19 passed in 1.90s`)
   - Verified malformed/boundary `compute_reward` inputs, Pydantic schema rejection (`extra="forbid"`, regexes), `write_lf` / `dump_json` / `load_json`, subprocess timeout CRLF normalization, `resolve_model` precedence/whitespace/`.env` discovery, non-transient LLM errors, empty `choices`, validation-error retry exhaustion, AST symbol map, all novelty-gate failure modes, specifier length/CRLF/`ClassDef` stub/`AnnAssign` rules, `declared_params`, `compile_changed`, subprocess `grade.py`, unavailable Docker/Harbor/`OSError`/corrupt `reward.txt`, mutator guards, empty/corrupt reporter logs, and CLI subcommand parsing.
4. **Integration, Packaging & End-to-End Suite (`tests/test_integration_e2e.py`):**
   - Command: `.venv\Scripts\python.exe -m pytest tests/test_integration_e2e.py -q` (`7 passed in 100.73s`)
   - Verified CLI execution from an external CWD, `.gitignore` exclusions, real `harbor lint` CLI on valid and corrupted `task.toml` bundles, real Git Bash (`bash -n`) syntax check of `test.sh`, isolated 7-stage end-to-end pipeline (Stages 1–7 + `report` with stubbed LLM and real git/pytest/Harbor lint/AST mutator), Stage 6 self-healing repair loop & repeated run idempotency, and real `click-base` Stages 1, 4, 5, 6 (`--runner local`), 7 (`--runner local`), and `report` in an isolated `tmp_path`.
5. **Security & Secret-Leakage Verification:**
   - Verified zero `shell=True`, zero `TODO`/`FIXME` stubs, zero leaked API keys in `artifacts/`, `evidence/`, `factory/`, and `git diff`.
   - Verified `forgebench --repo click-base plan` exits with `LLMError` (exit code 1) and writes no `plan.json` when no credentials are set.

---

## 7. Quantitative Test Results

Post-final-edit full suite command: `.venv\Scripts\python.exe -m pytest tests/ -v` (**52 passed, 4 skipped in 109.92s**).  
Individual suite runs post-final-edit:

| Test category | Tests executed | Passed | Failed | Skipped | Result |
|---|---:|---:|---:|---:|---|
| Existing offline suite (`tests/test_factory.py`) | 26 | 26 | 0 | 4 | PASS (4 gated by `FORGEBENCH_CLICK_REPO`) |
| Unit & failure-path tests (`tests/test_unit_comprehensive.py`) | 19 | 19 | 0 | 0 | PASS |
| Integration, packaging & E2E tests (`tests/test_integration_e2e.py`) | 7 | 7 | 0 | 0 | PASS |
| Real-Click Linux-profile integration (`FORGEBENCH_CLICK_REPO=click-base`, pre-final-edit run) | 4 | 2 | 2 | 0 | FAIL ON WINDOWS (111 POSIX tests skipped) |
| Full live pipeline (`forgebench --repo click-base` Stages 1–7) | 7 stages | 2 (`init-repo`, `plan`, `report`) + partial Stage 3 (`4/5`) | 1 (`synthesize` attempt 1) | 3 (`package`, `validate`, `mutate`) | PARTIAL / BLOCKED |

*(Note: In the table above, `test_unit_comprehensive.py` combines unit, security, boundary, and failure-path tests; `test_integration_e2e.py` combines packaging, Harbor lint integration, bash integration, repair-loop integration, and isolated E2E tests, matching the exact executed pytest commands without double counting.)*

---

## 8. Artifact Verification

| Artifact Path | Exists | Schema / Validation Result | Key Measured Findings |
| :--- | :--- | :--- | :--- |
| `forgebench_backend/artifacts/profile.json` | Yes | Valid `ProfileReport` | `commit_ok=True`, `tag_peels_to_sha=True`, `deterministic=True`, `p2p_universe=2434`, `flaky_tests=0`, `symbol_map=17 modules`, `exports=65` |
| `forgebench_backend/artifacts/plan.json` | Yes | Valid `Plan` | `base_sha=cf19179...`, `main_checked=True`, `main_head=08b803cf...`, `rounds=1`, `proposals=10`, `passed_novelty=9`, `selected=5` (all 5 axes covered) |
| `forgebench_backend/artifacts/specs/` | Yes (5 JSON files) | Valid `TaskSpec` JSONs | `4` passed `lint_instruction` (`cli-runner-capture-prompts`, `command-help-epilog`, `option-depends-on`, `regex-param-type`); `1` failed (`group-default-callback`) |
| `forgebench_backend/artifacts/candidates/` | Empty (`.gitkeep`) | N/A | No candidate passed Stage 4 on `forgebench_backend/` (blocked by attempt-1 test failures and Windows 111-test Linux P2P mismatch; incomplete `runs/` cleaned up) |
| `forgebench_backend/tasks/` | Empty (`.gitkeep`) | N/A | `0` Harbor task bundles generated on main workspace (only generated and verified in isolated E2E tests) |
| `forgebench_backend/evidence/summary.json` | Yes | Valid `reporter.export` JSON | `certified: []`, `tasks: []`, `llm.calls=32` (`42,944` prompt / `48,367` completion tokens, `1,353.9s`), `stage_seconds={"2-plan": 119.81, "3-specify": 983.97, "4-synthesize": 323.38}` |

---

## 9. Defects Discovered and Resolved

1. **`.env` discovery ignored CWD (`factory/llm.py`):** `_load_dotenv()` called `load_dotenv(override=False)` without `usecwd=True`, causing `python-dotenv` to search from the installed module directory rather than the caller's working directory. **Fix:** `find_dotenv(usecwd=True)`. **Regression test:** `test_resolve_model_reads_dotenv_without_overriding_env`.
2. **Missing-credentials check masked by `litellm` import & Windows Smart App Control (`factory/llm.py`):** `import litellm` ran before `resolve_model()`, and `litellm==1.112.1` failed on Windows Smart App Control loading `rust_bridge/_native.pyd`. **Fix:** Call `resolve_model()` before `import litellm`, strip whitespace on env vars, guard empty `resp.choices`, and use pure-Python `litellm==1.80.0` in `.venv`. **Regression tests:** `test_resolve_model_precedence_whitespace_and_missing_key`, `test_llm_retries_validation_error_and_handles_empty_choices`.
3. **Retired OpenRouter `:free` default model (`factory/llm.py`):** `DEFAULT_MODELS["OPENROUTER_API_KEY"]` pointed to `openrouter/qwen/qwen3-coder:free`, which returned HTTP `404` from OpenRouter. **Fix:** Updated default to `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` (verified via live completion probe).
4. **`--allow-no-main` broken in Stage 2 novelty gate (`factory/planner.py`):** `plan()` set `checked=True, main_sha=None` when `allow_no_main=True`, but `novelty_gate()` checked `if not main_checked or main_sha is None:` and still failed closed. **Fix:** Split `not main_checked` (fail closed) from `main_sha is None` (pass when `main_checked=True`). **Regression tests:** `test_end_to_end_pipeline_stages_1_to_7_isolated`, `test_planner_novelty_gate_all_failure_modes`.
5. **Class interface stubs rejected by anti-leakage linter (`factory/specifier.py`):** `_code_has_body()` only ignored `Expr(Constant)` and `Pass` inside `ClassDef`, flagging `def method(...): ...` and value-less `attr: Type` annotations inside `## Interface` blocks. **Fix:** Ignore `FunctionDef`, `AsyncFunctionDef`, and value-less `AnnAssign` inside `ClassDef` (method bodies are still checked individually by `ast.walk`). **Regression test:** `test_specifier_length_crlf_dunder_and_coined_private_identifier`.
6. **Unhandled `OSError` / non-float `reward.txt` in Harbor runner (`factory/validator.py`) & malformed `compute_reward` input (`factory/schemas.py`):** Guarded `lint_task()` and `harbor_trial()` against `OSError`/`ValueError` and `compute_reward()` against non-dict payloads. **Regression tests:** `test_compute_reward_boundary_and_malformed_inputs`, `test_validator_failure_paths_unavailable_harbor_docker_and_corrupt_reward`.

---

## 10. Remaining Limitations

### External Environment Blockers (Not Code Defects)
- **No Docker Engine / WSL2 on Host:** Prevents running `harbor run -a nop` and `harbor run -a oracle` inside Linux containers for Stage 6/7 certification (`certified` in `evidence/summary.json` remains `[]`).
- **Windows vs Linux `profile.json` Mismatch:** `artifacts/profile.json` contains 2,434 Linux-passing `pass_to_pass` tests; native Windows skips 111 POSIX-only tests, so Stage 4 `solution_no_regression` cannot pass on native Windows without running in Linux/WSL2.
- **No Paid Gemini / Anthropic API Keys:** `GEMINI_API_KEY` (`FORGEBENCH_MODEL=gemini/gemini-3-flash-preview`) and `ANTHROPIC_API_KEY` are unavailable in this environment.

### Pipeline / Model-Quality Limitations Observed
- With the free-tier OpenRouter model (`openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`), `group-default-callback` failed Stage 3 `lint_instruction` due to writing a `@click.group()` command body in `## Examples`, and `regex-param-type` failed 2 of 13 self-generated `f2p` assertions on synthesis attempt 1. Re-running on Linux/WSL2 with `gemini/gemini-3-flash-preview` (or `--attempts 3`) and Docker Engine is required to complete Stages 4–7 and achieve Harbor certification.

---

## 11. Final Certification Verdict

**Verdict:** **PARTIALLY COMPLETE**

- **Why not `FULLY VERIFIED AND CERTIFIED` or `IMPLEMENTATION COMPLETE, CERTIFICATION PARTIAL`:** While the factory implementation and expanded 52-test verification suite are complete and passing, `artifacts/candidates/`, `tasks/`, and certified entries in `evidence/summary.json` could not be produced on the main workspace because Docker Engine and WSL2 are absent, native Windows skips 111 Linux-only `pass_to_pass` tests from `artifacts/profile.json`, and 1/5 specs (`group-default-callback`) + Stage 4 synthesis did not complete under the free-tier model / Windows environment.
- **Why not `BLOCKED`:** Environment setup, editable CLI installation, comprehensive unit/integration/E2E testing (including real `click-base` Stages 1, 4, 5, 6, 7 local validation and real `harbor lint`), Stage 2 (`plan.json`), partial Stage 3 (`4/5` passing specs), and `report` (`evidence/summary.json`) all executed and passed.

---

## 12. Git and Delivery Information

- **Target Branch:** `main` (`origin/main`)
- **Base Commit Prior to Delivery:** `e6ba9da845aa020b00085639a0bdb19b4df3939ac`
- **Files Included in Delivery Commit:**
  - `.gitignore`, `forgebench_backend/.gitignore`
  - `forgebench_backend/factory/llm.py`, `planner.py`, `schemas.py`, `specifier.py`, `validator.py`
  - `forgebench_backend/tests/test_unit_comprehensive.py`, `tests/test_integration_e2e.py`
  - `forgebench_backend/artifacts/plan.json`, `forgebench_backend/artifacts/specs/*.json`
  - `forgebench_backend/evidence/summary.json`, `EVIDENCE.md`, `llm_calls.jsonl`, `timings.jsonl`, `llm_traces/*`, `final_audit.json`
  - `FINAL_TESTING_AND_CERTIFICATION_AUDIT.md`
- **Deliberately Excluded Files (Git-Ignored):** `Openrouter APIKEY.txt`, `forgebench_backend/.venv/`, `forgebench_backend/artifacts/venv/`, `forgebench_backend/artifacts/sandbox/`, `forgebench_backend/click-base/`, `forgebench_backend/artifacts/candidates/*/runs/`
- **Remote Push Status:** Executed after this file is committed (see final delivery response for resulting commit SHA and `git push` status).
