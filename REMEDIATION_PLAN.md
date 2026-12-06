# ForgeBench / Innodata — Remediation Plan

**Prerequisite:** Audit complete (`AUDIT_REPORT.md`, `REGRESSION_REPORT.md`, `ARCHITECTURE.md`). No refactoring begins until this plan is reviewed and approved.

---

## 1. Guiding Constraints

- Preserve all benchmark invariants and certification thresholds (`nop == 0.0`, `oracle == 1.0`, `0` P2P regressions, `kill_rate >= 2/3` over `>= 3` mutants, `runner == "harbor"` required for `certified`).
- Retain verified Innodata improvements (UTF-8 LF `run()`, `rmtree_force`, `venv_python`, `ensure_venv` marker, `make_sandbox` pre-checkout LF config, full-AST `FORBIDDEN_TEST_IMPORTS` check, `is_relative_to`, `_strip_outer_fence`, `try/finally` cleanup, `docker_available` `OSError` guard).
- Keep all edits incremental with full unit + regression test verification after each step.
- Never alter or delete `C:\Users\gaumi\Downloads\Forgebench--main.zip` or `artifacts/profile.json`.

---

## 2. Phase 5 — Controlled Code Remediation

### Step R1 (HIGH): Restore Strict `EditOp` Validation (`factory/schemas.py`)
- **Problem:** `EditOp._shape()` silently promotes `op="search_replace"` with `search=""` into `op="full_file"`, which can overwrite existing Click source files instead of triggering `complete_json` validation retry.
- **Change:**
  - Restore Original ForgeBench strict validation: `op="search_replace"` MUST have non-empty `search` and `replace is not None`; `op="full_file"` MUST have `content is not None`.
  - Update `SYNTH_SYSTEM` prompt note only if needed (already clearly states `full_file` is for creating/replacing a file and `search_replace` needs verbatim `search`).
- **Rollback:** Isolated to `EditOp._shape()` in `schemas.py` and its unit test.

### Step R2 (HIGH): Fix `cmd_run_all` Stale Task Artifacts & Post-Repair Validation Guard (`factory/cli.py`, `factory/reporter.py`)
- **Problem:**
  1. Per-task `try/except` in `cmd_run_all` leaves failed/stale `tasks/<tid>/` folders on disk, causing `reporter.export` to include failed tasks in `evidence/summary.json`.
  2. Inside the 2-round mutation loop, if `validate()` returns `vrep.passed == False` after repair, `cmd_run_all` still proceeds into `mutate()` on an invalid candidate.
- **Change:**
  - In `cmd_run_all`:
    - Before processing `tid`, track whether packaging succeeded; if `validate` fails (`not vrep.passed`) during the mutation repair loop, `break` out of the mutation loop without running `mutate()` on an unvalidated candidate.
    - In the `except (SystemExit, Exception)` handler (and if `not vrep.passed`), remove partial/stale `p["tasks"] / tid` via `rmtree_force` (or mark failed cleanly and ensure `reporter.export` filters or reflects invalid/stale bundles properly—removing an unvalidated `tasks/<tid>/` from `tasks/` guarantees `tasks/` contains only validated tasks while keeping `evidence/<tid>/error.txt` and `validation.json`).
  - Move inline `from .schemas import write_lf` in `cmd_run_all` to top-level imports.

### Step R3 (HIGH): Fix `llm.py` Failover Policy & Retry Bounds (`factory/llm.py`)
- **Problem:**
  1. Explicit `FORGEBENCH_MODEL` pins still fail over silently to `GEMINI_FALLBACK_MODELS`.
  2. Non-transient errors (`404 NotFoundError`, `400 BadRequestError`) on an intermediate fallback model abort immediately instead of trying remaining fallbacks like `gemini/gemini-2.5-pro`.
  3. Up to `5 × 3 × 3 = 45` API calls can occur under sustained `429`/`503`.
- **Change:**
  - Only expand `_model_candidates()` when using the default Gemini selection (or add an explicit opt-in flag/env var `FORGEBENCH_GEMINI_FALLBACK=1` if failover on pinned models is desired).
  - Allow model-unavailable errors (`NotFoundError`, `BadRequestError` for unknown model, `404`) during failover across `GEMINI_FALLBACK_MODELS` (excluding `401`/`403` auth failures and non-fallback primary non-transient errors), and keep `gemini/gemini-2.5-pro` reachable as the final fallback.
  - Cap `retries_per_model` for fallback models (e.g., 2 retries on fallbacks) and log fallback events explicitly.
  - Search `--root / ".env"` as well as CWD in `_load_dotenv()` (via `set_log_dir` or explicit `load_dotenv` path) so running from outside `forgebench_backend/` still picks up `<root>/.env`.

### Step R4 (MEDIUM): Consolidate Duplicated Logic & Harden `validator.py`, `mutator.py`, `packager.py`
- **`mutator.py`:** Replace duplicated `if runner == "auto":` logic with `from .validator import _resolve_runner` (renamed `resolve_runner`).
- **`validator.py`:**
  - In `_local_lint_task(task_dir)`, also verify at least one `tests/test_forge_*.py` module exists and run `TaskConfig.model_validate` when `harbor` Python module is importable.
  - Guard `float(rewards[0].read_text(...).strip())` in `harbor_trial` against `ValueError` (returning `(None, digest)` if corrupted).
  - Persist `ValidationReport` in `finally` or before re-raising if `repair()` raises `SystemExit`, preserving audit history of failed attempts.
- **`packager.py`:** Move inline `import shutil` in `with_solution` to top-level; use `with open(...)` in `grade_py()`.
- **`synthesizer.py` & `profiler.py`:**
  - In `check_test_file`, inspect AST statements recursively (or `ast.walk` excluding function/class defs) for top-level `if`/`try` imports of new Click symbols and `from click import *`.
  - In `profiler.run_pytest_once`, raise if `proc.returncode not in (0, 5)` so failing baseline runs cannot produce a misleading `deterministic=True` report.

### Step R5 (LOW): Restore Non-Obvious Explanatory Comments
- Restore key "why" comments stripped from Original ForgeBench in `profiler.py` (`8.5.1^{commit}` tag peeling), `planner.py` (why `origin/main` is checked), `specifier.py` (why `12-token` string-masked window is used), `synthesizer.py` (why `nop` vs `sol` runs use fresh clones), and `mutator.py` (why stillborn mutants are skipped).

---

## 3. Phase 4 — Regression & Verification Test Suite

Extend `forgebench_backend/tests/test_factory.py` (and/or add `tests/test_regression.py`) to verify all fixes and original contracts:

1. **Contract & Regression Tests (Offline):**
   - `EditOp` rejects `op="search_replace"` with `search=""` (prevents silent overwrite of existing files).
   - `cmd_run_all` removes stale/failed `tasks/<tid>/` when Stage 6 (`validate`) or `repair` fails, and skips Stage 7 (`mutate`) if validation fails after repair.
   - `llm.complete_json` respects explicit `FORGEBENCH_MODEL` pinning by default, and when failover is active, continues past `404`/model errors to `gemini/gemini-2.5-pro`.
   - `validator.validate(..., runner="local")` executes the repair loop on `nop != 0.0` / `oracle != 1.0` and persists `validation.json`.
   - `_local_lint_task` rejects missing feature test file or invalid `task.toml`.
   - `synthesizer.api_conformance` verifies `add` (exact params), `modify` (superset params), and `class` `__init__` signatures.
   - `profiler.verify_commit` and `profiler.build_symbol_map` against a temp git repo with an annotated tag.
   - `packager` `test.sh` + `grade.py` real `bash` execution test (where `bash` is available) verifying `tests/` restore after tampering, `SIGTERM` trap -> `0.0`, partial F2P -> `k/N`, and single P2P failure -> `0.0`.
2. **Real-Click Integration Tests (`FORGEBENCH_CLICK_REPO`):**
   - Re-verify `test_gate_rejects_bad_solution` and `test_gate_rejects_test_that_passes_on_nop` on Windows, and document/run full 30-test pass in Linux/WSL2 once `python3-venv` is installed.
3. **Docker / Harbor End-to-End Verification (Gated on Environment):**
   - Run `harbor lint`, `validate --runner harbor`, `mutate --runner harbor`, and `run-all` once Docker Engine + LLM API key are available (never substituted with mocks).

---

## 4. Phase 6 — Workspace & Source Distribution Cleanup

1. Verify `forgebench_backend/` contains clean separation:
   - Source (`factory/`), tests (`tests/{test_factory,test_regression}.py`), pinned baseline (`artifacts/profile.json`), config (`pyproject.toml`, `MANIFEST.in`, `.gitignore`, `.gitattributes`), docs (`README.md`).
   - Generated/runtime artifacts (`artifacts/venv/`, `.venv/`, `click-base/`, `__pycache__/`, `*.egg-info/`, `evidence/jobs/`, `artifacts/sandbox/`, `artifacts/staging_tasks/`, `artifacts/profile_runs/`) remain excluded by `.gitignore` and `MANIFEST.in`.
2. Verify `python -m build --sdist` and root archive creation produce clean source distributions containing **zero** virtual environments, `click-base`, `.pyc` files, or `.env` secrets.
3. Flag external `C:\Users\gaumi\Documents\GitHub\innodata.zip` (which contains `.git/`, `.venv/`, `artifacts/venv/`, `click-base/`) for removal or replacement with `dist/innodata-forgebench-src.zip` / `forgebench_backend/dist/forgebench-0.1.0.tar.gz`.

---

## 5. Execution Status (Phases 4–6 Completed)

| Phase / Step | Status | Outcome |
| :--- | :--- | :--- |
| **Phase 4** (Regression Tests) | **Done** | Added 23 tests in `forgebench_backend/tests/test_regression.py`; recorded 17 baseline failures in `REGRESSION_REPORT.md` prior to source edits. |
| **Phase 5 — R1** (`EditOp`) | **Done** | Restored strict validation in `schemas.py`; updated `test_edit_validation_rejects_malformed` in `test_factory.py`. |
| **Phase 5 — R2** (`run-all`, `reporter`) | **Done** | Staged bundles in `artifacts/staging_tasks/`, quarantined failures to `evidence/<tid>/failed_task/`, guarded `mutate()` on `vrep.passed`, hardened `reporter.export()`. |
| **Phase 5 — R3** (`llm.py`) | **Done** | Respected pinned `FORGEBENCH_MODEL`, separated auth/malformed/model-unavailable/transient errors, enforced 8/10 call budgets, added `raw_decode` scan & root `.env` load, logged redacted metadata. |
| **Phase 5 — R4** (Harden Stage 1/4/5/6/7) | **Done** | Shared `resolve_runner`, added `TaskConfig` + feature-test local lint, `try/finally` `validation.json`, `harbor_trial` float guard, `profiler` exit/failure guard, `synthesizer` recursive module-level import check, `packager` `with open` + top-level `shutil`. |
| **Phase 5 — R5** (Explanatory Comments) | **Done** | Restored non-obvious "why" comments across `profiler.py`, `planner.py`, `specifier.py`, `synthesizer.py`, and `mutator.py`. |
| **Phase 6** (Packaging & Clean Install) | **Done** | Added `MANIFEST.in`, updated `.gitignore` & `README.md`, preserved `artifacts/profile.json` (`SHA256: 62DB65A7...`), built `forgebench-0.1.0.tar.gz` & `innodata-forgebench-src.zip`, verified clean `pip install -e .` + `49 passed, 4 skipped` with real Git Bash execution. |
