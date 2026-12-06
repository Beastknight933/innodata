# ForgeBench / Innodata — Regression & Verification Report

**Audit Date:** 2026-12-05  
**Reference Implementation:** `Forgebench--main.zip` (`Forgebench--main/forgebench/`)  
**Target Under Review:** `c:\Users\gaumi\Documents\GitHub\innodata\forgebench_backend`

---

## 1. Observed Execution Results (No Mock Substitution, No Fabricated Passes)

| Check / Suite | Environment & Scope | Observed Result | Notes |
| :--- | :--- | :--- | :--- |
| **Offline Unit Suite** (`pytest tests/ -v`) | Windows `.venv` (Python `3.12.10`, `pytest 9.2.0`), no `FORGEBENCH_CLICK_REPO` | **26 passed, 4 skipped** (`3.58s`) | Covers reward contract, linter, test-file rules, static spec audit, `solve.sh`/`test.sh` LF & bash syntax (`C:\WINDOWS\system32\bash.EXE`), mutation operators, `EditOp` coercion, `rmtree_force`, `venv_python`, `run`, `extract_json`, mocked `cli run-all`, mocked `complete_json` failover, `novelty_gate`, local lint + `reporter.export`. |
| **Real-Click Integration Suite** (`FORGEBENCH_CLICK_REPO=click-base pytest tests/ -v`) | Windows `.venv` + pinned `click-base` (`cf19179`) + Linux `artifacts/profile.json` | **28 passed, 2 failed** (`104.91s`) | `test_gate_rejects_bad_solution` **PASSED** (`solution_f2p_pass`); `test_gate_rejects_test_that_passes_on_nop` **PASSED** (`nop_all_fail`). `test_pipeline_gates_pass_and_patch_is_clean` & `test_mutation_gate_end_to_end` **FAILED** at `solution_no_regression` (`111 pinned tests regressed` — Click skips 111 POSIX tests on `win32` that are in the Linux `profile.json`). |
| **Harbor Schema & Lint Check** (`harbor==0.25.0`) | Windows `.venv`, synthetic `Candidate` packaged via `packager.build_task` | **PASSED** (`ok=True`, `findings=[]`) | Verified `TaskConfig.model_validate` succeeds and `harbor lint --json --ignore shared-verifier` passes (raw `harbor lint` emits only `shared-verifier`, matching design). |
| **Harbor CLI Flag Compatibility** (`harbor run --help`) | `harbor 0.25.0` CLI | **VERIFIED** | Flags `-p`, `-a`, `-e`, `-o`, `--job-name`, `-y`, `-q` all exist in `0.25.0`. |
| **Live LLM Stages (2–4)** | Not executed | **NOT RUN (Blocked)** | No `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENROUTER_API_KEY` configured. |
| **Live Docker / Harbor Trials (6–7)** | Not executed | **NOT RUN (Blocked)** | Docker Desktop daemon not running (`//./pipe/dockerDesktopLinuxEngine` unavailable); WSL2 lacks `pip`/`venv`/`harbor`. |

---

## 2. Behavioral Diff Matrix: Original ForgeBench vs. Innodata

### 2.1 Confirmed Regressions & Behavioral Hazards

| ID | Area | Original ForgeBench Behavior | Innodata Behavior | Impact |
| :--- | :--- | :--- | :--- | :--- |
| **REG-1** | `factory/schemas.py` (`EditOp._shape`) | `op="search_replace"` with empty `search` raises `ValueError`. | `op="search_replace"` with `search=""` and `replace`/`content` is silently coerced to `op="full_file"`. | **HIGH:** If an LLM omits `search` while intending to patch an existing Click file (e.g. `src/click/core.py`), `apply_edits` overwrites the whole file instead of rejecting at schema validation. Original test `test_edit_validation_rejects_malformed` was rewritten to assert coercion. |
| **REG-2** | `factory/cli.py` (`cmd_run_all`) | Aborts on first task exception; never exports partial failed `tasks/<tid>/` folders from the same run. | Catches `(SystemExit, Exception)` per task and writes `error.txt`, then runs `export()`. Also enters `mutate()` on `rnd == 1` even if `validate()` failed after `repair()`. | **HIGH:** If `build_task` succeeded (Stage 5) or an older `tasks/<tid>/` existed before Stage 3/4/6/7 failed, `reporter.export` includes the stale/failed task in `evidence/summary.json`. Running `mutate()` on a validation-failed candidate wastes runs and can misreport status. |
| **REG-3** | `factory/llm.py` (`_completion_with_failover`) | Uses pinned `model` (`gemini/gemini-2.5-pro` default) directly without silent model switching. | Defaults to `gemini/gemini-3-flash-preview` and runs `_model_candidates()` failover across `GEMINI_FALLBACK_MODELS` for *any* `gemini/*` model, but aborts immediately on non-transient errors (`404`/`400`). | **HIGH:** Even when `FORGEBENCH_MODEL` is explicitly pinned, transient errors switch models silently; conversely, if a fallback model returns `404`/`400`, it crashes instead of reaching `gemini/gemini-2.5-pro`. Retries multiply up to `3 × 5 × 3 = 45` calls. |

### 2.2 Medium-Severity Divergences & Duplication

| ID | Area | Observation | Impact |
| :--- | :--- | :--- | :--- |
| **DIV-1** | `factory/mutator.py` vs. `factory/validator.py` | `validator.py` extracted `_resolve_runner(runner)`, whereas `mutator.py#L227-L228` duplicates the `"auto"` resolution logic inline. | **MEDIUM:** Duplicated runner selection logic across stages. |
| **DIV-2** | `factory/validator.py` (`_local_lint_task`) | Checks 7 fixed filenames + LF + TOML/JSON parse, but does not verify `tests/<test_module>.py` exists or run `TaskConfig.model_validate` when `harbor` Python module is installed. | **MEDIUM:** Local mode can pass structural lint even if the feature test file is missing or `task.toml` violates Harbor schema. |
| **DIV-3** | `factory/llm.py` (`extract_json`) | Adds `json_repair` fallback when `json.loads` fails. | **MEDIUM:** Repairs trailing commas nicely, but on truncated/malformed JSON containing Python source strings (`EditOp`, `test_content`) it can silently alter code or extract wrong brace spans when prose includes `{...}`. |

### 2.3 Confirmed Improvements to Retain

| Area | Improvement | Verified? |
| :--- | :--- | :--- |
| `schemas.py` (`run`, `rmtree_force`, `venv_python`) | UTF-8 binary pipe handling + CRLF normalization (`run`), read-only packfile cleanup (`rmtree_force`), cross-platform venv lookup (`venv_python`). | Verified by `test_run_preserves_lf_on_stdin`, `test_rmtree_force_clears_readonly_files`, `test_venv_python_cross_platform`. |
| `cli.py` (`cmd_init_repo`) & `synthesizer.py` (`make_sandbox`) | Configures `core.autocrlf=false` and `core.eol=lf` *before* `git checkout` (`--no-checkout` clone). | Verified via `click-base` checkout and `evaluate_edit_set` sandbox runs on Windows. |
| `profiler.py` (`ensure_venv`) | Uses `venv_python()` and `.forgebench_ready` marker so interrupted `pip install` recovers cleanly. | Verified via `_repo_py()` integration run. |
| `planner.py` (`novelty_gate`) | Handles missing `CHANGES.md` without `FileNotFoundError` and normalizes `\` in `target_files`. | Verified by `test_planner_novelty_gate_and_select`. |
| `synthesizer.py` (`check_test_file`, `assert_click_from`, cleanup) | Walks full AST for `FORBIDDEN_TEST_IMPORTS` (catches nested imports), allows `from click import <submodule>`, uses `Path.is_relative_to()`, wraps sandboxes in `try/finally`. | Verified by `test_test_file_rules`. |
| `mutator.py` (`_importable`, cleanup) | Imports all 9 `click.*` modules instead of 5; `try/finally` cleanup around `base` and `tmp`. | Verified by code inspection; runtime covered partially by `test_mutation_gate_end_to_end` (failed later on Windows `p2p` skip). |
| `llm.py` (`_strip_outer_fence`, `LITELLM_LOCAL_MODEL_COST_MAP`) | Preserves inner markdown fences inside JSON strings; silences remote cost map fetch failure. | Verified by `test_llm_extract_json_handles_fences_prose_and_empty`. |
| `validator.py` (`docker_available`, `_harbor_bin`) | Catches `OSError` if `docker` binary missing; locates `harbor` next to `sys.executable`. | Verified via code inspection & `harbor lint` check. |
| `test_factory.py` | Removed tautological `or True` in `test_pipeline_gates_pass_and_patch_is_clean`; added 16 offline tests. | Verified by offline pytest run (`26 passed`). |

---

## 3. Missing Test Coverage Identified

1. **No regression test protecting existing files from `EditOp` empty-search overwrites.**
2. **No test for `cmd_run_all` cleaning up / excluding failed or unvalidated tasks from `tasks/` and `evidence/summary.json`.**
3. **No test for `llm.py` failover behavior on non-transient (`404`/`400`) fallback errors or explicit `FORGEBENCH_MODEL` pinning.**
4. **No unit test for `validator.validate(..., runner="local")` end-to-end (including repair loop on `nop != 0.0` or `oracle != 1.0`, and persistence of `validation.json` if `repair` raises).**
5. **No unit test for `synthesizer.api_conformance` (`add` exact param order, `modify` subset params, `class` constructor inspection).**
6. **No unit test for `profiler.verify_commit` (annotated tag peeling), `profiler.build_symbol_map`, or `profiler.profile` deterministic vs. flaky intersection.**
7. **No behavioral execution test of `packager` `test.sh` + `grade.py` inside `bash` (testing `tests/` tampering restore, `SIGTERM` trap -> `0.0`, partial F2P -> `k/N`, P2P regression -> `0.0`).**
8. **No executed Docker/Harbor integration tests (`harbor run -a nop` / `-a oracle` / `mutator(runner="harbor")`).**

---

## 4. Phase 4 — Pre-Remediation Regression Suite Baseline

Before modifying any production code under `forgebench_backend/factory/`, `forgebench_backend/tests/test_regression.py` (23 tests covering all 11 mandatory regression items plus R4 checks) was executed against the unmodified Innodata codebase using Python `3.14.5` (`pytest 9.2.0` with existing `.venv\Lib\site-packages` pure-Python dependencies; `forgebench_backend/.venv/Scripts/python.exe` references `C:\Program Files\Python312\python.exe` which is absent on this host).

### 4.1 Baseline Summary (Pre-Fix)

| Suite | Command / Scope | Observed Result |
| :--- | :--- | :--- |
| `tests/test_regression.py` | Offline regression suite (unmodified `factory/`) | **17 failed, 5 passed, 1 skipped** (`9.80s`) |
| `tests/test_factory.py` | Existing unit suite (unmodified `factory/`, no `FORGEBENCH_CLICK_REPO`) | **25 passed, 1 failed, 4 skipped** (`4.65s`) — `test_test_sh_has_exit_trap_and_pinned_checkout` failed with `OSError: [WinError 1920]` when `shutil.which("bash")` resolved the Windows Store `WindowsApps\bash.EXE` alias in the sandbox. |

### 4.2 Recorded Phase 4 Failures on Unmodified Code

| Test | Observed Failure | Root Cause Confirmed |
| :--- | :--- | :--- |
| `test_reg01_edit_op_rejects_empty_search_replace` | `DID NOT RAISE (ValidationError, ValueError)` | `EditOp._shape()` silently coerced `op="search_replace"` (`search=""`) to `op="full_file"`. |
| `test_reg02a_cmd_run_all_quarantines_failed_task_and_keeps_diagnostics` | `tasks/task-one` remained on disk (`validation=FAIL mutation=PASS`) | `cmd_run_all` leaves failed `tasks/<tid>/` bundles in `tasks/` and still runs `mutate()`. |
| `test_reg02b_cmd_run_all_clears_stale_certified_task_on_later_failure` | `tasks/task-stale` remained and `certified: ['task-stale']` was exported | Stale pre-existing bundles/evidence are not cleared/quarantined on failure in `cmd_run_all`. |
| `test_reg02c_reporter_export_rejects_failed_incomplete_and_stale_tasks` | `summary["certified"]` returned `['task-has-error', 'task-stale-spec', 'task-valid']` | `reporter.export()` ignores `error.txt` and `candidate.json`/`spec.json` mismatches. |
| `test_reg03a_cmd_run_all_never_mutates_when_initial_validation_fails` | `mutate_calls == ['task-one']` | `cmd_run_all` entered the mutation loop without checking `vrep.passed`. |
| `test_reg03b_cmd_run_all_never_mutates_after_failed_repair_validation` | `len(mutate_calls) == 2` | `cmd_run_all` ran `mutate()` on `rnd == 1` after post-repair `validate()` returned `passed=False`. |
| `test_reg04_explicit_forgebench_model_is_respected` | Calls spilled to `gemini-3.6-flash`, `gemini-3.5-flash`, `gemini-3.7-flash` | `_model_candidates()` unconditionally appends `GEMINI_FALLBACK_MODELS` even when `FORGEBENCH_MODEL` is explicitly set. |
| `test_reg05_gemini_failover_handles_model_not_found_and_logs` | Raised `NotFoundError` immediately on first model | `_completion_with_failover()` re-raises `404`/`400` model-not-found errors instead of failing over. |
| `test_reg07_retry_and_fallback_obey_strict_global_api_budget` | `assert 15 <= 8` | Unbounded `3 retries * 5 models = 15` calls per `complete_json` attempt (up to 45 total). |
| `test_reg07b_extract_json_ignores_prose_braces` | Returned `{'below': {'passed': True, 'violations': []}}` | Naive `find("{")..rfind("}")` spanned across `{see notes}` in prose and triggered `json_repair`. |
| `test_reg08_local_lint_detects_missing_feature_test_module` | `_local_lint_task` returned `True` | Missing `tests/test_forge_*.py` module was not checked. |
| `test_reg09_local_lint_validates_task_toml_against_task_config` | `_local_lint_task` returned `True` | `task.toml` was parsed via `tomllib.loads` without `TaskConfig.model_validate`. |
| `test_reg10_validation_history_preserved_when_repair_raises_system_exit` | `evidence/hist-keep/validation.json` missing | `validate()` only persisted `ValidationReport` after the loop instead of `try/finally`. |
| `test_reg12_profiler_failing_baseline_cannot_produce_deterministic_profile` | `DID NOT RAISE RuntimeError` | `run_pytest_once()` / `profile()` accepted `exit_code == 1` and produced a profile. |
| `test_reg14_synthesizer_api_conformance_and_nested_module_imports` | `if True: from click.utils import add_fn` not flagged | `check_test_file()` only inspected direct `tree.body` nodes for new-symbol imports. |
| `test_reg15_validator_local_repair_loop_and_corrupted_reward` | `ValueError: could not convert string to float: 'not-a-float'` | `harbor_trial()` called `float(...)` without guarding malformed `reward.txt`. |
| `test_reg16_mutator_uses_shared_resolve_runner` | `getattr(mut_mod, 'resolve_runner', None)` is `None` | `mutator.py` duplicated `runner == "auto"` logic instead of sharing `validator.resolve_runner`. |

**Passed in Phase 4 baseline (5):** `test_reg06` (3 cases: `401`, `403`, `400` non-model malformed request do not trigger fallback), `test_reg11a_grade_py_actual_subprocess_execution`, `test_reg13_profiler_verify_commit_and_build_symbol_map`.  
**Skipped in Phase 4 baseline (1):** `test_reg11b_bash_test_sh_and_grade_py_actual_execution` (in Windows sandbox, `WindowsApps\bash.EXE` fails with `WinError 1920`, WSL returns `Wsl/E_ACCESSDENIED`, and Git Bash `C:\Programs\Git\bin\bash.exe` fails MSYS2 `\BaseNamedObjects` creation with `0xC0000022`).

---

## 5. Phase 5 & Phase 6 — Post-Remediation Verification Results

All regressions (`REG-1`–`REG-3`), divergences (`DIV-1`–`DIV-3`), and coverage gaps (`1`–`7` in §3) were resolved in Phase 5 (`R1`–`R5`) and verified in Phase 6:

| Check / Suite | Environment & Scope | Observed Result | Notes |
| :--- | :--- | :--- | :--- |
| **Offline Unit & Regression Suite (Sandboxed)** (`pytest tests/ -v`) | Windows sandbox, Python `3.14.5`, `pytest 9.2.0` (`test_factory.py` + `test_regression.py`), no `FORGEBENCH_CLICK_REPO` | **48 passed, 5 skipped** (`8.71s`) | All 30 `test_factory.py` offline tests (26 + 4 skipped) and 22/23 `test_regression.py` tests passed; `test_reg11b` skipped inside Windows sandbox (`0xC0000022` / `WinError 1920`). |
| **Clean Source Install + Full Bash Execution Suite** | Extracted `dist/innodata-forgebench-src.zip` -> fresh `python -m venv` -> `pip install -e .` + `C:\Programs\Git\bin` on `PATH` (Python `3.14.5`) | **49 passed, 4 skipped** (`24.61s`) | `forgebench --help` succeeded; `test_test_sh_has_exit_trap_and_pinned_checkout` and `test_reg11b_bash_test_sh_and_grade_py_actual_execution` **PASSED** using real Git Bash (`1.0` tamper-restore, `0.5` partial F2P, `0.0` P2P regression, `0.0` `SIGTERM` trap). |
| **PEP 517 Sdist Build** (`python -m build --sdist`) | Clean extracted `forgebench_backend/` | **PASSED** (`forgebench-0.1.0.tar.gz`, 41 entries) | Excludes `.git`, `.venv`, `artifacts/venv`, `click-base`, `__pycache__`, `.pyc`, `.env`. |
| **Real-Click Integration Suite** (`FORGEBENCH_CLICK_REPO=click-base`) | Clean Python `3.14.5` temp venv + pinned `click-base` (`cf19179`) + Linux `artifacts/profile.json` | **2 passed, 2 failed** (`178.93s`) | `test_gate_rejects_bad_solution` **PASSED**; `test_gate_rejects_test_that_passes_on_nop` **PASSED**. `test_pipeline_gates_pass_and_patch_is_clean` & `test_mutation_gate_end_to_end` **FAILED** solely at `solution_no_regression` (`111 pinned tests regressed` — Windows Click skips 111 POSIX tests present in Linux `profile.json`). |
| **Live LLM Stages (2–4)** | Not executed | **NOT RUN (Blocked)** | `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` unset. |
| **Live Docker / Harbor Trials (6–7)** | Not executed | **NOT RUN (Blocked)** | Docker runtime unavailable on host and WSL2 inaccessible; Harbor certification **not complete** (no mocked Harbor runs substituted). |
