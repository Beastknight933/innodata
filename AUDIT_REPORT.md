# ForgeBench / Innodata — Engineering Audit Report

**Audit Date:** 2026-12-05 (Updated after Phases 4–6 Recovery)  
**Reference Implementation (Source of Truth):** `Forgebench--main.zip` (`Forgebench--main/forgebench/`, `README.md`, `LICENSE`; audited in Phases 1–3)  
**Audited Workspace:** `c:\Users\Krish\Downloads\innodata\innodata` (base HEAD `e6ba9da845aa020b00085639a0bdb19b4df939ac`, with Phases 4–6 recovery applied)  
**Audit Scope:** Phases 1–6 (Repository Audit, Pipeline Verification, Subsystem Audit, Regression Suite Implementation, Controlled Remediation R1–R5, and Workspace & Packaging Cleanup).

---

## 1. Executive Summary

Innodata (`forgebench_backend/`) preserves the core 7-stage ForgeBench architecture (`profiler` → `planner` → `specifier` → `synthesizer` → `packager` → `validator` → `mutator` + `reporter`) and introduces cross-platform (Windows) fixes, sandbox `try/finally` cleanup, LLM JSON fence/repair improvements, and automated tests.

During Phases 1–3, comparing every module against Original ForgeBench identified **3 High-severity regressions/hazards**, **3 Medium-severity issues**, and **2 Low-severity maintainability issues**. In **Phases 4–6**, regression tests covering every finding were written first (`forgebench_backend/tests/test_regression.py`), remediations `R1`–`R5` were applied incrementally, and packaging hygiene was restored:

| Severity | Finding | Location | Status After Phase 5/6 |
| :--- | :--- | :--- | :--- |
| **HIGH** | `EditOp._shape()` silently coerced malformed `search_replace` (`search=""`) into `full_file` overwrites | `forgebench_backend/factory/schemas.py` | **FIXED (R1)** — Rejects empty `search`; `test_factory.py` & `test_reg01` pass |
| **HIGH** | `cmd_run_all` left failed/stale `tasks/<tid>/` bundles eligible for `reporter.export` and invoked `mutate()` after failed validation/repair | `factory/cli.py`, `factory/reporter.py` | **FIXED (R2)** — Stages in `artifacts/staging_tasks/`, quarantines to `evidence/<tid>/failed_task/`, guards `mutate()` on `vrep.passed`, enforces consistency in `reporter.export` |
| **HIGH** | `llm.py` overrode explicit `FORGEBENCH_MODEL`, aborted on `404`/model-not-found fallback errors, and multiplied retries (up to 45 calls) | `forgebench_backend/factory/llm.py` | **FIXED (R3)** — Respects pinned `FORGEBENCH_MODEL` by default, classifies auth vs malformed vs model-unavailable vs transient errors, enforces `MAX_API_CALLS_PER_COMPLETION=8` / `MAX_TOTAL_API_CALLS=10`, logs metadata without secrets |
| **MEDIUM** | `_local_lint_task` skipped feature test presence & `TaskConfig` validation; `validate()` lost history on `SystemExit`; `mutator.py` duplicated `resolve_runner`; `profiler.py` accepted non-zero pytest exits; `check_test_file` missed conditional module-level imports | `validator.py`, `mutator.py`, `profiler.py`, `synthesizer.py`, `packager.py` | **FIXED (R4)** — All checks implemented and verified by `test_reg08`–`test_reg16` |
| **MEDIUM** | `extract_json` brace scanning spanned `{...}` in prose before `json_repair` | `forgebench_backend/factory/llm.py` | **FIXED (R3)** — `JSONDecoder.raw_decode` scans valid JSON objects before `json_repair` fallback (`test_reg07b` passes) |
| **MEDIUM** | `test_edit_validation_rejects_malformed` altered to assert coercion; missing unit coverage for local validation, `api_conformance`, `profiler`, and `bash` execution | `tests/test_factory.py`, `tests/test_regression.py` | **FIXED (Phase 4 & R1)** — Restored `test_edit_validation_rejects_malformed`; added 23 tests in `test_regression.py` |
| **LOW** | Non-obvious explanatory "why" comments stripped; inline imports in `cli.py` and `packager.py`; stale bytecode/archive clutter | `factory/*.py`, `MANIFEST.in`, `.gitignore` | **FIXED (R5 & Phase 6)** — Comments restored, inline imports moved to top level, `MANIFEST.in` + clean source dists verified |
| **ENV / PRE-EXISTING** | `artifacts/profile.json` holds `2,434` Linux-passing tests (`111` skipped by Click on `win32`); Docker/WSL2 Harbor runtime unavailable; no LLM API keys set | Environment + `profile.json` | **OPEN (ENV BLOCKER)** — `profile.json` preserved byte-for-byte; live LLM & Docker/Harbor trials blocked on environment |

---

## 2. Phase 1 — Repository & Git History Audit

### 2.1 File Inventory & Classification

| Category | Path (relative to `innodata/`) | Status vs. Original ForgeBench |
| :--- | :--- | :--- |
| **Root Metadata / Docs** | `.gitattributes`, `.gitignore`, `LICENSE`, `README.md` | `LICENSE` identical; `README.md` adapted to `Innodata` + `forgebench_backend/` |
| **Backend Config** | `forgebench_backend/.gitattributes`, `forgebench_backend/.gitignore`, `forgebench_backend/pyproject.toml`, `forgebench_backend/README.md` | Modified (`text=auto eol=lf`, `click-base/`, `json-repair`, `python-dotenv`, `pythonpath = ["."]`) |
| **Source Code** | `forgebench_backend/factory/__init__.py` | Identical |
| **Source Code (Modified)** | `forgebench_backend/factory/{cli,llm,mutator,packager,planner,profiler,reporter,schemas,specifier,synthesizer,validator}.py` | All 11 active modules modified (formatting + behavioral changes audited in §4) |
| **Tests** | `forgebench_backend/tests/test_factory.py` | Expanded from 14 tests (299 lines) to 30 collected items (770 lines) |
| **Pinned Baseline Data** | `forgebench_backend/artifacts/profile.json` | Identical (`414,341` bytes; `2,434` P2P tests, `0` flaky, `17` Click modules) |
| **Directory Placeholders** | `artifacts/candidates/.gitkeep`, `artifacts/specs/.gitkeep`, `evidence/.gitkeep`, `tasks/.gitkeep` | Identical |
| **Ignored Local Environments** | `forgebench_backend/.venv/`, `forgebench_backend/artifacts/venv/`, `forgebench_backend/click-base/`, `forgebench_backend/forgebench.egg-info/`, `__pycache__/`, `.pytest_cache/` | Runtime/local only; excluded by `.gitignore` |
| **External Archive Risk** | `C:\Users\gaumi\Documents\GitHub\innodata.zip` (outside repo root) | Contains `28,693` entries including `.git/`, `.venv/`, `artifacts/venv/`, `click-base/` |

**Note on Missing Generated Artifacts:** `artifacts/plan.json`, `artifacts/specs/*.json`, `artifacts/candidates/*/`, `tasks/*/`, and `evidence/summary.json` have **not** been generated yet because no LLM API keys are configured and Docker Desktop is not running.

### 2.2 Git History Analysis (`innodata` `main`)

1. `3a6bc55` (`2026-12-03 20:30`): Initial commit (`.gitattributes`, `README.md`).
2. `fa1ea6e` (`2026-12-03 21:07`): Bulk creation of `forgebench_backend/` (already modified/formatted relative to `Forgebench--main.zip`), `LICENSE`, `.gitignore`.
3. `da094f7` (`2026-12-03 21:27`): Cross-platform & cleanup updates (`schemas.rmtree_force`, `schemas.venv_python`, UTF-8 binary `run()`, `EditOp` coercion, `validator._harbor_bin` / `_local_lint_task`, `mutator._importable` expansion, `synthesizer` `try/finally` + `is_relative_to`).
4. `b1be67a` (`2026-12-03 21:33`): `llm.py` (`json-repair`, Gemini Flash failover, `.env`), `cli.py` (`cmd_init_repo` LF config, per-task `try/except` in `cmd_run_all`), expanded unit tests.
5. `e6ba9da` (`2026-12-04 18:36`): `README.md` full sync (with `CodeRelay` → `Innodata` rename), `python-dotenv>=1.0` in `pyproject.toml`, `click-base/` in `forgebench_backend/.gitignore`, `_repo_py()` helper in `test_factory.py`.

---

## 3. Phase 2 — Seven-Stage Pipeline & Contract Verification

| Stage | Module | Input Contract | Output Contract | Verification Result |
| :--- | :--- | :--- | :--- | :--- |
| **1. Profile** | `profiler.py` | Pinned `click-base` (`cf19179`) | `artifacts/profile.json` (`ProfileReport`) | Verified `profile.json` validates against `ProfileReport` (`2,434` P2P, `0` flaky). `verify_commit` peels `8.5.1^{commit}`. `run_pytest_once` does not check non-zero pytest exit codes (inherited). |
| **2. Plan** | `planner.py` | `ProfileReport`, git repo | `artifacts/plan.json` (`Plan`) | Checks 5 orthogonal axes (`types`, `options`, `formatting`, `context`, `termui_testing`), `symbol_collision`, `git_history`, `upstream_main` (fail-closed), `changelog`, `shape`. Requires LLM API key + `origin/main` (or `--allow-no-main`). |
| **3. Specify** | `specifier.py` | `FeatureProposal`, `ProfileReport` | `artifacts/specs/<id>.json` (`TaskSpec`) | Static `lint_instruction` enforces `700..7000` chars, blocks file/line/private/diff/test/code-body leaks. `revise_spec` silently returns unrevised `spec` if all 3 revision drafts fail lint (inherited). |
| **4. Synthesize** | `synthesizer.py` | `TaskSpec`, `ProfileReport`, pinned repo | `artifacts/candidates/<id>/candidate.json` (`Candidate`), `solution.patch`, `<mod>.py`, `instruction.md` | Isolates all edits in fresh sandboxes (`core.autocrlf=false`, `core.eol=lf`), never modifies base `click-base`. Runs 14-gate chain (`edits_apply` → `compiles` → `test_file_rules` → `f2p_declared` → `patch_nonempty` → `patch_applies` → `collected` → `nop_all_fail` → `solution_f2p_pass` → `solution_no_regression` → `api_conformance` → `leak_lint` → `spec_audit` → `leak_lint_final`). |
| **5. Package** | `packager.py` | `Candidate` | `tasks/<id>/` Harbor 0.25 bundle | Verified `TaskConfig.model_validate` and `harbor lint --json --ignore shared-verifier` pass on `harbor==0.25.0`. Enforces LF-only (`assert_lf_only`) and `EXIT`-trap hardened `tests/test.sh`. |
| **6. Validate** | `validator.py` | `tasks/<id>/`, `Candidate` | `evidence/<id>/validation.json` (`ValidationReport`) | Runs `harbor lint` → `nop` (`0.0`) → `oracle` (`1.0`) with up to 3 repair iterations. Local fallback clearly tagged `runner="local"`. Blocked from live Docker validation because Docker Engine is stopped. |
| **7. Mutate & Report** | `mutator.py`, `reporter.py` | `Candidate`, `tasks/<id>/` | `evidence/<id>/mutation.json`, `evidence/summary.json`, `EVIDENCE.md` | Generates AST mutations strictly on patch-added `src/` lines, checks `_importable` + `git apply --check`, requires `killed/evaluated >= 2/3` (`>= 3` mutants). `reporter.export` strictly requires `runner == "harbor"` on both `validation` and `mutation` for `certified`. |

### Pipeline Invariants Check
- **Base repo immutability:** Verified (`make_sandbox` clones into `artifacts/sandbox/...`; `assert_click_from` verifies `Path.is_relative_to` against sandbox `src/`).
- **Exact commit pinning:** Verified (`CLICK_SHA = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"`, `click-base` verified at `cf19179...` and `8.5.1^{commit}`).
- **Untouched repo F2P failure & Oracle pass:** Verified on `test_gate_rejects_bad_solution` and `test_gate_rejects_test_that_passes_on_nop`; full positive pass verified structurally, blocked on native Windows at `solution_no_regression` due to Linux `profile.json`.

---

## 4. Phase 3 — Critical Subsystem Audit

### 4.1 LLM (`factory/llm.py`) — **Fixed in R3**
- **Provider & Model Selection:** Added `OPENROUTER_API_KEY` (`openrouter/qwen/qwen3-coder:free`) and changed Gemini default from `gemini/gemini-2.5-pro` to `gemini/gemini-3-flash-preview`. Explicit `FORGEBENCH_MODEL` pins are now respected by default (`FORGEBENCH_GEMINI_FALLBACK=1` opts in to Gemini fallback when pinned).
- **`.env` Loading:** `_load_dotenv()` checks both `<root>/.env` (via `set_log_dir`) and CWD without overriding exported environment variables.
- **Error Classification & Budget (R3):** `_classify_error()` separates `auth` (`401`/`403`), `bad_request` (`400` non-model errors), `model_unavailable` (`404` or model-not-found `400`), and `transient` (`429`/`500`/`502`/`503`/`504`). Auth and malformed-request errors never retry or fall back; model-unavailable errors advance immediately across fallbacks; transient retries and fallbacks obey `MAX_API_CALLS_PER_COMPLETION = 8` and `MAX_TOTAL_API_CALLS = 10`.
- **JSON Extraction & Repair (R3):** `_strip_outer_fence` preserves inner markdown fences; `_scan_json_object` uses `json.JSONDecoder.raw_decode` to skip `{prose}` braces before falling back to `json_repair`.
- **Logging & Trace Security:** Logs `selected_model`, `model`, `fallback_reason`, `attempt_count`, and `total_api_calls` to `llm_calls.jsonl` (including failed calls) while `_sanitize_text()` redacts configured API key values.

### 4.2 Schemas & Synthesizer (`factory/schemas.py`, `factory/synthesizer.py`) — **Fixed in R1/R4/R5**
- **Strict EditOp Validation (R1):** Restored strict validation in `EditOp._shape()`: `op="search_replace"` requires non-empty `search` and `replace is not None`.
- **Sandbox Isolation & Windows Fixes (Retained):** `make_sandbox` sets `core.autocrlf=false` and `core.eol=lf` *before* `git checkout`; `rmtree_force` clears read-only packfile bits; `try/finally` eliminates leaked sandboxes; `assert_click_from` enforces `Path.is_relative_to`.
- **Test-File Rules (R4):** `_module_level_nodes()` traverses module-level `if`/`try`/`with`/`for`/`match` statements (without descending into `def`/`class`) so conditional/wildcard module-level imports from `click` cannot bypass `nop` collection survival checks, while preserving all anti-leakage checks.

### 4.3 Packager (`factory/packager.py`) — **Hardened in R4**
- **Harbor Structure & Reproducibility:** `Dockerfile` pins `python:3.12-slim`, clones `pallets/click` at `cf19179...`, and pins `pytest==8.4.1`, `pytest-json-report==1.5.0`. `task.toml` validates against `TaskConfig`.
- **Verifier Integrity & Reward Contract:** `tests/test.sh` and `tests/grade.py` (`with open(...)` cleanup applied in R4) enforce `compute_reward`, restore `tests/` at `cf19179`, and guard against `SIGTERM`/`SIGINT` via `EXIT` traps (verified via real Git Bash execution in `test_reg11b`).

### 4.4 Validator, Mutator, Profiler & Reporter (`validator.py`, `mutator.py`, `profiler.py`, `reporter.py`, `cli.py`) — **Fixed in R2/R4/R5**
- **Staging & Quarantine (R2):** `cmd_run_all` clears stale per-task artifacts before running, stages bundles in `artifacts/staging_tasks/`, aborts without calling `mutate()` whenever initial or post-repair `validate()` fails, promotes validated+mutated bundles to `tasks/<tid>/`, and moves failed bundles to `evidence/<tid>/failed_task/` with `error.txt`.
- **Certification Integrity (R2):** `reporter.export` excludes any task with `error.txt`, incomplete files, mismatched `candidate.json`/`spec.json`, `evaluated < 3`, failed validation/mutation, or non-`harbor` runners from `summary["certified"]`.
- **Local Lint & Validation History (R4):** `_local_lint_task` verifies `tests/test_forge_*.py` + `spec.json`-referenced test modules and runs `TaskConfig.model_validate` when `harbor` is importable; `harbor_trial` guards malformed `reward.txt`; `validate()` persists `validation.json` in `try/finally` even if `repair()` raises `SystemExit`.
- **Shared Runner & Baseline Integrity (R4):** `mutator.mutate` imports `validator.resolve_runner`; `profiler.run_pytest_once` and `profiler.profile` fail on non-`(0, 5)` exit codes or any failed/error test outcomes so failing baselines cannot emit `deterministic=True`.

### 4.5 Configuration & Packaging Hygiene (`pyproject.toml`, `MANIFEST.in`, `.gitignore`, `.gitattributes`) — **Cleaned in Phase 6**
- `.gitattributes` uses `text=auto eol=lf` across both roots; all tracked source, test, config, and markdown files verified LF-only (`0` CR bytes).
- Added `forgebench_backend/MANIFEST.in` and updated `.gitignore` to exclude `artifacts/staging_tasks/` alongside `.venv/`, `artifacts/venv/`, `click-base/`, `__pycache__/`, `*.egg-info/`, and `dist/`.
- Built and inspected clean source archives (`forgebench_backend/dist/forgebench-0.1.0.tar.gz` and `dist/innodata-forgebench-src.zip`) and verified clean editable installation (`python -m venv`, `pip install -e .`, `forgebench --help`, `pytest tests/`).

---

## 5. Final Unresolved Issues & Environment Blockers

1. **No LLM Credentials Configured:** `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, and `OPENROUTER_API_KEY` remain unset, blocking live execution of Stages 2–4 (`plan`, `specify`, `synthesize`, `llm_spec_audit`).
2. **Docker / Harbor Container Runtime Unavailable:** `docker` is not available on this Windows host and WSL2 is inaccessible (`Wsl/E_ACCESSDENIED` inside sandbox); live Harbor Docker trials (`validate --runner harbor`, `mutate --runner harbor`, and `certified` task generation) remain **unexecuted** and **not complete**.
3. **Linux Baseline vs. Native Windows Suite:** `forgebench_backend/artifacts/profile.json` (`SHA256: 62DB65A7C7EA9422D8EC43465BA026B9FFC50C10D66726694B2D0DA076F4A419`, `414,341` bytes) remains preserved byte-for-byte with `2,434` Linux-passing tests. Running `FORGEBENCH_CLICK_REPO=click-base` on native Windows passes `test_gate_rejects_bad_solution` and `test_gate_rejects_test_that_passes_on_nop` while `test_pipeline_gates_pass_and_patch_is_clean` and `test_mutation_gate_end_to_end` hit the 111 POSIX tests skipped by Click on `win32` (`solution_no_regression`). Full 53/53 execution requires Linux/WSL2.
4. **Host Python / Pre-Packaged Venv Portability Note:** The host carries Python `3.14.5`, while the inherited `.venv/` and `artifacts/venv/` directories left from the prior machine point to a nonexistent `C:\Program Files\Python312\python.exe`. A fresh `python -m venv` + `pip install -e .` from the clean source distribution works cleanly on Python `3.14.5`, and Git Bash (`C:\Programs\Git\bin\bash.exe`) executes `test.sh` outside the Windows sandbox (whereas `WindowsApps\bash.EXE` raises `WinError 1920` and MSYS2 fails `0xC0000022` inside the Windows sandbox).
