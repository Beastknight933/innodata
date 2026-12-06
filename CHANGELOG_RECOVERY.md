# ForgeBench / Innodata — Recovery Changelog (`Phases 4–6`)

**Date:** 2026-12-05  
**Base Commit:** `e6ba9da845aa020b00085639a0bdb19b4df939ac` (`main`)  
**Execution Order Followed:** Phase 4 (Regression Tests First) → Phase 5 (`R1`–`R5` Individually) → Phase 6 (Workspace & Packaging Cleanup)

---

## 1. Phase 4 — Regression Test Suite (Written Pre-Remediation)

Added [`forgebench_backend/tests/test_regression.py`](forgebench_backend/tests/test_regression.py) (23 test cases) before changing any production module in `forgebench_backend/factory/`:

- `test_reg01_edit_op_rejects_empty_search_replace` (`R1`)
- `test_reg02a_cmd_run_all_quarantines_failed_task_and_keeps_diagnostics`, `test_reg02b_cmd_run_all_clears_stale_certified_task_on_later_failure`, `test_reg02c_reporter_export_rejects_failed_incomplete_and_stale_tasks` (`R2`)
- `test_reg03a_cmd_run_all_never_mutates_when_initial_validation_fails`, `test_reg03b_cmd_run_all_never_mutates_after_failed_repair_validation` (`R2`)
- `test_reg04_explicit_forgebench_model_is_respected`, `test_reg05_gemini_failover_handles_model_not_found_and_logs`, `test_reg06_auth_and_malformed_request_do_not_trigger_fallback` (3 cases), `test_reg07_retry_and_fallback_obey_strict_global_api_budget`, `test_reg07b_extract_json_ignores_prose_braces` (`R3`)
- `test_reg08_local_lint_detects_missing_feature_test_module`, `test_reg09_local_lint_validates_task_toml_against_task_config`, `test_reg10_validation_history_preserved_when_repair_raises_system_exit` (`R4`)
- `test_reg11a_grade_py_actual_subprocess_execution`, `test_reg11b_bash_test_sh_and_grade_py_actual_execution` (actual execution of `grade.py` and adapted `test.sh` under `bash`)
- `test_reg12_profiler_failing_baseline_cannot_produce_deterministic_profile`, `test_reg13_profiler_verify_commit_and_build_symbol_map`, `test_reg14_synthesizer_api_conformance_and_nested_module_imports`, `test_reg15_validator_local_repair_loop_and_corrupted_reward`, `test_reg16_mutator_uses_shared_resolve_runner` (`R4`)

**Observed Phase 4 Pre-Fix Baseline:** `17 failed, 5 passed, 1 skipped` on `tests/test_regression.py`; `25 passed, 1 failed, 4 skipped` on `tests/test_factory.py` (all 17 regression failures recorded in [`REGRESSION_REPORT.md`](REGRESSION_REPORT.md)).

---

## 2. Phase 5 — Controlled Remediations (`R1`–`R5`)

### R1 — Restore Strict `EditOp` Validation
- **Changed Files:** `forgebench_backend/factory/schemas.py`, `forgebench_backend/tests/test_factory.py`
- **Changes:** Removed silent `search=""` → `op="full_file"` coercion in `EditOp._shape()`, requiring non-empty `search` and `replace is not None` for `search_replace`. Restored `test_edit_validation_rejects_malformed` in `tests/test_factory.py`.
- **Verification:** `test_reg01` passed (`1 passed`); `tests/test_factory.py` ran cleanly (`25 passed, 4 skipped`, plus pre-existing `WindowsApps\bash.EXE` alias `WinError 1920` in sandbox).
- **Rollback:** `git checkout -- forgebench_backend/factory/schemas.py forgebench_backend/tests/test_factory.py`

### R2 — Failed/Stale Task Isolation, Mutation Guard, and Certification Consistency
- **Changed Files:** `forgebench_backend/factory/cli.py`, `forgebench_backend/factory/reporter.py`
- **Changes:**
  - Moved `write_lf` (and `rmtree_force`, `shutil`) imports to top-level in `cli.py`.
  - Cleared stale `tasks/<tid>/`, `artifacts/staging_tasks/<tid>/`, and prior `validation.json`/`mutation.json`/`error.txt`/`failed_task/` at the start of each `cmd_run_all` iteration.
  - Staged `build_task`, `validate`, and `mutate` in `artifacts/staging_tasks/`, promoting to `tasks/<tid>/` only when `vrep.passed and mrep.passed`, and moving failed/incomplete bundles into `evidence/<tid>/failed_task/` with `error.txt`.
  - Added strict `if vrep.passed:` and `if not vrep.passed: break` guards so `mutate()` is never called after failed validation or failed post-repair validation.
  - Hardened `reporter.export()` (`_safe_load_model`, `_safe_load_json`) to reject tasks from `summary["certified"]` when `error.txt` exists, `candidate.json`/`spec.json`/`test_module` is missing or mismatched, `evaluated < 3`, or `nop != 0.0`/`oracle != 1.0`.
- **Verification:** `test_reg01`–`test_reg03b` passed (`6 passed`); offline `test_factory.py` passed (except pre-existing sandbox `WindowsApps\bash.EXE`).
- **Rollback:** `git checkout -- forgebench_backend/factory/cli.py forgebench_backend/factory/reporter.py`

### R3 — LLM Pinning, Error Classification, Budget, Redacted Logging & JSON Parsing
- **Changed Files:** `forgebench_backend/factory/llm.py`
- **Changes:**
  - Separated `_resolve_model_policy()` so explicitly pinned `FORGEBENCH_MODEL` never silently falls back unless `FORGEBENCH_GEMINI_FALLBACK=1` is opted in.
  - Added `_classify_error()` distinguishing `auth` (`401`/`403`), `bad_request` (non-model `400`), `model_unavailable` (`404`/model-not-found `400`), and `transient` (`429`/`500`/`502`/`503`/`504`).
  - Enforced `MAX_API_CALLS_PER_COMPLETION = 8` and `MAX_TOTAL_API_CALLS = 10` (`fallback_retries = 2`).
  - Added `_scan_json_object()` using `json.JSONDecoder.raw_decode` ahead of `_repair_json()` to ignore `{prose}` braces.
  - Loaded `<root>/.env` in `_load_dotenv()` via `set_log_dir()`, logged `selected_model`, `model`, `fallback_reason`, `attempt_count`, and `total_api_calls` (including failed calls), and redacted API key values via `_sanitize_text()`.
- **Verification:** `test_reg01`–`test_reg07b` passed (`13 passed`); `test_llm_*` in `test_factory.py` passed.
- **Rollback:** `git checkout -- forgebench_backend/factory/llm.py`

### R4 — Hardened Local Lint, Validator, Mutator, Packager, Synthesizer & Profiler
- **Changed Files:** `forgebench_backend/factory/validator.py`, `forgebench_backend/factory/mutator.py`, `forgebench_backend/factory/packager.py`, `forgebench_backend/factory/synthesizer.py`, `forgebench_backend/factory/profiler.py`, `forgebench_backend/tests/test_factory.py`
- **Changes:**
  - `validator.py`: Exported `resolve_runner` (keeping `_resolve_runner` alias); `_local_lint_task` checks `TaskConfig.model_validate` (when `harbor` is importable), presence of `tests/test_forge_*.py`, and `spec.json`-referenced test modules; `harbor_trial` guards malformed `reward.txt` `float()` parsing; `validate()` persists `validation.json` inside `try/finally` even when `repair()` raises `SystemExit`.
  - `mutator.py`: Replaced duplicated `runner == "auto"` logic with `validator.resolve_runner`.
  - `packager.py`: Moved inline `import shutil` to top-level; updated `grade_py()` to use `with open(...)` context managers.
  - `synthesizer.py`: Added `_module_level_nodes()` in `check_test_file()` to catch conditional/try module-level imports and `from click import *` while preserving all existing anti-leakage checks.
  - `profiler.py`: Rejected non-`(0, 5)` exit codes and any `"failed"`/`"error"` outcomes in `run_pytest_once()`, and required `runs >= 1`, `exit_code == 0`, and non-empty `p2p` in `profile()`.
  - `test_factory.py`: Probed `bash` executability in `test_test_sh_has_exit_trap_and_pinned_checkout` so Windows Store AppExecutionAlias stubs (`WinError 1920`) do not mask absent `bash`.
- **Verification:** Full offline suite passed (`48 passed, 5 skipped` in Windows sandbox; `49 passed, 4 skipped` with Git Bash outside sandbox).
- **Rollback:** `git checkout -- forgebench_backend/factory/{validator,mutator,packager,synthesizer,profiler}.py forgebench_backend/tests/test_factory.py`

### R5 — Explanatory Comments
- **Changed Files:** `forgebench_backend/factory/{profiler,planner,specifier,synthesizer,mutator}.py`
- **Changes:** Restored concise "why" comments on annotated tag `^{commit}` peeling, `origin/main` fail-closed novelty checks, 12-token string masking, `PYTHONPATH` `assert_click_from` + disposable `nop`/`sol` sandboxes, and stillborn/null-reward conservative handling in `mutator.py`.
- **Verification:** `48 passed, 5 skipped in 8.71s`; `artifacts/profile.json` SHA256 verified unchanged (`62DB65A7C7EA9422D8EC43465BA026B9FFC50C10D66726694B2D0DA076F4A419`).

---

## 3. Phase 6 — Workspace & Packaging Cleanup

- Added [`forgebench_backend/MANIFEST.in`](forgebench_backend/MANIFEST.in) and excluded `artifacts/staging_tasks/` in [`.gitignore`](.gitignore) and [`forgebench_backend/.gitignore`](forgebench_backend/.gitignore).
- Removed stale Python 3.12 `__pycache__/` (including leftover `test_regression.cpython-312-pytest-9.2.0.pyc`) and stale `forgebench.egg-info/`.
- Preserved `forgebench_backend/artifacts/profile.json` byte-for-byte (`414,341` bytes, `SHA256: 62DB65A7C7EA9422D8EC43465BA026B9FFC50C10D66726694B2D0DA076F4A419`).
- Synced [`README.md`](README.md) and [`forgebench_backend/README.md`](forgebench_backend/README.md) with R1/R3/test counts and normalized LF endings (`0` CR bytes across source/tests/docs).
- Built and verified clean source distributions:
  - `forgebench_backend/dist/forgebench-0.1.0.tar.gz` (41 entries via `python -m build --sdist`)
  - `dist/innodata-forgebench-src.zip` (clean full-repository source archive; zero `.git`, `.venv`, `artifacts/venv`, `click-base`, `__pycache__`, `.pyc`, or `.env` files)
- Verified clean installation from the extracted source archive (`python -m venv`, `pip install -e .`, `forgebench --help`, and `pytest tests/` -> **49 passed, 4 skipped** with Git Bash executing `test_reg11b`).

---

## 4. Remaining Unresolved Issues & Environment Blockers

1. **No LLM API Keys Set:** Stages 2–4 live runs (`plan`, `specify`, `synthesize`, `llm_spec_audit`) cannot execute until `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENROUTER_API_KEY` is provided.
2. **No Docker / Harbor Container Runtime:** Docker is absent on this Windows host and WSL2 is inaccessible in sandbox; `harbor run -a nop`/`oracle` and `mutator(runner="harbor")` were not executed, and Harbor certification is **not complete**.
3. **Linux vs. Windows `profile.json` Discrepancy:** Native Windows `FORGEBENCH_CLICK_REPO=click-base` passes negative gates (`test_gate_rejects_bad_solution`, `test_gate_rejects_test_that_passes_on_nop`) and fails positive `solution_no_regression` tests (`111 pinned tests regressed` skipped on `win32`). Full 53/53 execution and Harbor certification require running in Linux/WSL2 with Docker and an LLM API key.
4. **Local Pre-Existing `.venv` / `artifacts/venv`:** Inherited `.venv/` and `artifacts/venv/` directories on disk reference `C:\Program Files\Python312\python.exe` (absent on this host); recreating `.venv/` with `python -m venv .venv && pip install -e .` resolves this cleanly on Python `>=3.12`.
