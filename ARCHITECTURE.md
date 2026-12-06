# ForgeBench / Innodata — System Architecture

## 1. Overview

ForgeBench (`forgebench_backend/`) is a 7-stage deterministic benchmark factory that converts a pinned clone of `pallets/click` (`8.5.1`, commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) into self-contained **Harbor 0.25** coding evaluation tasks. Every inter-stage handoff uses strict Pydantic v2 models (`ConfigDict(extra="forbid")`), and LLM outputs are treated as untrusted proposals until validated by deterministic static checks, `git apply`, isolated test execution, and AST mutation testing.

---

## 2. Pipeline Architecture & Data Contracts

```text
pallets/click (tag 8.5.1 -> cf19179e8e2fd54c601378cec9e0d21bb12b6fb1)
  │
  ▼ [1] profiler.py
  ├── Input:  pinned click-base checkout
  ├── Action: verify HEAD == SHA, peel 8.5.1^{commit}, 3x deterministic pytest, AST symbol scan
  └── Output: artifacts/profile.json (ProfileReport: 2,434 p2p_universe, exports, symbol_map)
  │
  ▼ [2] planner.py
  ├── Input:  ProfileReport + git repository (including origin/main unless --allow-no-main)
  ├── Action: LLM proposes >=2 features per axis; deterministic novelty_gate (5 checks) + select()
  └── Output: artifacts/plan.json (Plan: proposals, verdicts, 5 selected task IDs across 5 axes)
  │
  ▼ [3] specifier.py
  ├── Input:  FeatureProposal + ProfileReport
  ├── Action: LLM writes problem-first instruction.md; lint_instruction() rejects leaks
  └── Output: artifacts/specs/<task-id>.json (TaskSpec)
  │
  ▼ [4] synthesizer.py
  ├── Input:  TaskSpec + ProfileReport + click-base + pinned venv
  ├── Action: LLM emits EditSet + test module -> sandbox clone -> git diff -> 14-gate chain + spec_audit
  └── Output: artifacts/candidates/<task-id>/{candidate.json, solution.patch, <mod>.py, instruction.md}
  │
  ▼ [5] packager.py
  ├── Input:  Candidate
  ├── Action: render Harbor 0.25 bundle (task.toml, Dockerfile, solve.sh, test.sh, grade.py, spec.json)
  └── Output: tasks/<task-id>/ (or artifacts/staging_tasks/<task-id>/ during run-all before promotion)
  │
  ▼ [6] validator.py
  ├── Input:  tasks/<task-id>/ (or staging) + Candidate
  ├── Action: harbor lint (or TaskConfig + feature-test local lint) -> nop (0.0) -> oracle (1.0); up to 3 repair() loops; always persists ValidationReport
  └── Output: evidence/<task-id>/validation.json (ValidationReport)
  │
  ▼ [7] mutator.py + reporter.py
  ├── Input:  Candidate + validated bundle (run-all never enters mutate() if validation fails)
  ├── Action: AST mutations on added src/ lines -> git diff -> oracle run -> kill rate >= 2/3 (>=3 mutants)
  └── Output: promoted tasks/<task-id>/ (or evidence/<task-id>/failed_task/ + error.txt on failure), evidence/<task-id>/mutation.json, evidence/summary.json, EVIDENCE.md
```

### Inter-Stage Contract Inventory (`factory/schemas.py`)

| Model | Producer | Consumers | File Path |
| :--- | :--- | :--- | :--- |
| `ProfileReport` | `profiler.profile` | `planner`, `specifier`, `synthesizer`, `validator`, `mutator`, `reporter` | `artifacts/profile.json` |
| `Plan` | `planner.plan` | `cli` (`specify`..`run-all`), `reporter` | `artifacts/plan.json` |
| `TaskSpec` | `specifier.generate_spec` / `revise_spec` | `synthesizer` | `artifacts/specs/<task-id>.json` |
| `Candidate` | `synthesizer.synthesize` / `repair` | `packager`, `validator`, `mutator`, `reporter` | `artifacts/candidates/<task-id>/candidate.json` |
| `ValidationReport` | `validator.validate` | `cli`, `reporter` | `evidence/<task-id>/validation.json` |
| `MutationReport` | `mutator.mutate` | `cli`, `reporter` | `evidence/<task-id>/mutation.json` |
| `StageTiming` | `reporter.timed` | `reporter.export` | `evidence/timings.jsonl` |

---

## 3. Orthogonal Task Axes (`factory/schemas.py`)

| Axis | Click Modules Targeted | Scope |
| :--- | :--- | :--- |
| `types` | `click.types` | `ParamType` system, value conversion, shell completion |
| `options` | `click.core`, `click.parser` | `Option`/`Argument`/`Parameter` keyword args, validation, defaults |
| `formatting` | `click.formatting`, `click.exceptions` | Help/usage/error formatting helpers and rendering |
| `context` | `click.core`, `click.globals` | `Context`/`Command`/`Group` resolution, inheritance, invocation |
| `termui_testing` | `click.termui`, `click.utils`, `click.testing` | Terminal UI utilities and `CliRunner` test utilities |

---

## 4. Isolation, Anti-Leakage, and Verifier Integrity Boundaries

1. **Source Repository Immutability:** `click-base` is cloned once (`init-repo`) and never edited in place. All patch generation (`sb`), `nop` checks (`nop`), solution verification (`sol`), `git apply --check` (`applycheck`), and mutant evaluations (`mutbase`, `mut*`) run in disposable clones under `artifacts/sandbox/`.
2. **Import Path Guard (`synthesizer.assert_click_from`):** Before every `pytest` run in a sandbox, `PYTHONPATH=<sandbox>/src` is injected and verified with `Path(click.__file__).resolve().is_relative_to((tree / "src").resolve())` so the shared pinned venv cannot silently import unpatched Click.
3. **Anti-Leakage & Spec-Alignment:**
   - `specifier.lint_instruction` blocks file paths, line numbers, diffs, test/grading vocabulary, private identifiers, code bodies, missing public API names, and (post-synthesis) solution-private names and 12-token normalized code overlaps.
   - `synthesizer.audit_spec` combines deterministic literal/exception/exit-code checking (`static_spec_audit`) with an independent LLM audit (`llm_spec_audit`) that inspects only `instruction.md` and the feature tests—revising the specification rather than silently weakening tests.
4. **Verifier Reward Contract (`packager.py` + `schemas.compute_reward`):**
   - `tests/test.sh` runs in Harbor `shared` mode (`verifier.environment_mode = "shared"`) so `tests/conftest.py` fixtures resolve.
   - Before collection, `git checkout --quiet cf19179... -- tests && git clean -fdq -- tests` restores the pinned baseline test tree against agent tampering.
   - `EXIT`/`TERM`/`INT` shell traps guarantee `/logs/verifier/reward.txt` receives a valid float (`0.0` on crash/timeout/missing report/any `pass_to_pass` failure, `1.0` if all P2P + F2P pass, else `passed_f2p / total_f2p`).
5. **Certification & Failure-Quarantine Boundary (`cli.py` + `reporter.export`):**
   - `cmd_run_all` clears stale per-task bundle/evidence before running `tid`, executes Stages 5–7 in `artifacts/staging_tasks/<tid>/`, skips `mutate()` whenever `validation` or post-repair `validation` fails, promotes passing bundles to `tasks/<tid>/`, and moves failed/incomplete bundles into `evidence/<tid>/failed_task/` with `error.txt`.
   - `reporter.export` only places `tid` in `summary["certified"]` when `error.txt` is absent, `candidate.json` matches `tests/spec.json` and `tests/<test_module>.py`, `validation_passed == True` (`nop == 0.0`, `oracle == 1.0`), `mutation_passed == True` (`evaluated >= 3`, kill rate >= 2/3), and both `validation_runner == "harbor"` and `mutation_runner == "harbor"`.
   - `--runner local` executes the identical reward function in local sandboxes for offline debugging and is strictly excluded from `certified`.

---

## 5. Workspace Separation Model

| Concern | Path | Git Tracked? | Notes |
| :--- | :--- | :--- | :--- |
| **Source Code & Tests** | `forgebench_backend/factory/`, `forgebench_backend/tests/{test_factory,test_regression}.py` | Yes | Python package `forgebench` (`>=3.12`) + offline/regression tests |
| **Pinned Baseline Profile** | `forgebench_backend/artifacts/profile.json` | Yes | Linux-generated `2,434` P2P universe + AST symbol map |
| **Dependencies & Packaging** | `forgebench_backend/pyproject.toml`, `forgebench_backend/MANIFEST.in` | Yes | Managed via `pip install -e .` and `python -m build --sdist` |
| **Runtime Environments** | `forgebench_backend/.venv/`, `artifacts/venv/`, `click-base/`, `dist/` | No (`.gitignore`) | Machine-local / build outputs; excluded from source archives |
| **Staging & Failed Diagnostics** | `artifacts/staging_tasks/`, `evidence/<tid>/failed_task/` | No / Tracked if exported | Ephemeral staging isolated from `tasks/`; failed bundles quarantined with diagnostics |
| **Generated Task Outputs** | `artifacts/{plan.json,specs,candidates}`, `tasks/` | Tracked when generated | Reproducible pipeline artifacts; `tasks/` holds validated bundles |
| **Evidence & Audit Logs** | `evidence/{summary.json,EVIDENCE.md,llm_calls.jsonl,llm_traces,timings.jsonl,<tid>/}` | Tracked when generated (except `evidence/jobs/`) | Machine-checked audit trail |
| **Documentation & Reports** | `README.md`, `forgebench_backend/README.md`, `*_REPORT.md`, `ARCHITECTURE.md`, `REMEDIATION_PLAN.md`, `CHANGELOG_RECOVERY.md` | Yes | Project specs and recovery audit documentation |
