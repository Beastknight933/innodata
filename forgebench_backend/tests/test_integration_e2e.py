"""Integration, end-to-end, packaging, and real-Click pipeline tests for ForgeBench."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from factory import cli as cli_mod
from factory import llm as llm_mod
from factory import mutator as mut_mod
from factory import packager as pkg_mod
from factory import planner as plan_mod
from factory import profiler as prof_mod
from factory import reporter as rep_mod
from factory import schemas as sch
from factory import specifier as spec_mod
from factory import synthesizer as syn_mod
from factory import validator as val_mod
from tests.test_factory import API, EDIT, INSTRUCTION, TESTS

ROOT = Path(__file__).resolve().parent.parent


def _find_bash() -> str | None:
    found = shutil.which("bash")
    if found:
        return found
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    return str(git_bash) if git_bash.is_file() else None


def _init_mini_click_repo(repo: Path) -> str:
    """Create a minimal git repo pinned at CLICK_SHA structure (with tag 8.5.1) for fast isolated E2E tests."""
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "docs").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    sch.write_lf(repo / "docs" / "README.md", "Docs\n")
    sch.write_lf(
        repo / "pyproject.toml",
        '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n'
        '[project]\nname = "click"\nversion = "8.5.1"\n',
    )
    sch.write_lf(repo / "src" / "click" / "__init__.py", "from .utils import make_str as make_str\n")
    for sub in ("core", "exceptions", "formatting", "parser", "termui", "testing", "types"):
        sch.write_lf(repo / "src" / "click" / f"{sub}.py", "")
    sch.write_lf(
        repo / "src" / "click" / "utils.py",
        "import typing as t\n\n\ndef make_str(value: t.Any) -> str:\n    return str(value)\n",
    )
    sch.write_lf(
        repo / "tests" / "conftest.py",
        "import pytest\n\n@pytest.fixture\ndef runner():\n    return object()\n",
    )
    sch.write_lf(
        repo / "tests" / "test_testing.py",
        "from click.utils import make_str\n\ndef test_make_str():\n    assert make_str(123) == '123'\n",
    )
    sch.write_lf(repo / "CHANGES.md", "Version 8.5.1\n- Initial release.\n")

    sch.run(["git", "init", "-q"], cwd=repo, check=True)
    sch.run(["git", "config", "user.email", "ci@example.com"], cwd=repo, check=True)
    sch.run(["git", "config", "user.name", "CI"], cwd=repo, check=True)
    sch.run(["git", "config", "core.autocrlf", "false"], cwd=repo, check=True)
    sch.run(["git", "config", "core.eol", "lf"], cwd=repo, check=True)
    sch.run(["git", "add", "."], cwd=repo, check=True)
    sch.run(["git", "commit", "-q", "-m", "pinned base"], cwd=repo, check=True)
    return sch.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True).stdout.strip()


# ------------------------------------------------------------------ packaging & CLI subprocess
def test_cli_entrypoint_and_report_from_external_cwd(tmp_path):
    """Verify editable-installed `forgebench` CLI executes cleanly from outside the package dir."""
    proc = sch.run([sys.executable, "-m", "factory.cli", "--help"], cwd=tmp_path, check=True)
    assert "run-all" in proc.stdout

    rproc = sch.run([sys.executable, "-m", "factory.cli", "--root", str(tmp_path), "report"], cwd=tmp_path, check=True)
    assert "certified: []" in rproc.stdout
    summary = json.loads((tmp_path / "evidence" / "summary.json").read_text(encoding="utf-8"))
    assert summary["base_commit"] == sch.CLICK_SHA
    assert summary["certified"] == []


def test_gitignore_excludes_sensitive_and_generated_paths():
    root_gi = (ROOT.parent / ".gitignore").read_text(encoding="utf-8")
    backend_gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", ".env.*", ".venv/", "click-base/", "artifacts/venv/", "artifacts/sandbox/", "evidence/jobs/"):
        assert pattern in root_gi or pattern in backend_gi


# ------------------------------------------------------------------ Harbor & Bash verifier integration
def test_harbor_lint_real_cli_accepts_valid_and_rejects_broken_task(tmp_path):
    if not val_mod.harbor_available():
        pytest.skip("harbor CLI not available")

    spec = sch.TaskSpec(
        task_id="harbor-lint-demo",
        axis="termui_testing",
        title="Demo",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["b1", "b2", "b3"],
        lint=sch.LintResult(passed=True),
    )
    cand = sch.Candidate(
        task_id="harbor-lint-demo",
        spec=spec,
        edit_set=sch.EditSet(source_edits=[EDIT], test_content=TESTS, f2p=["test_short_text_unchanged"]),
        patch="diff --git a/src/click/utils.py b/src/click/utils.py\n",
        f2p=["tests/test_forge_harbor_lint_demo.py::test_short_text_unchanged"],
        p2p=["tests/test_basic.py::test_x"],
        test_module="test_forge_harbor_lint_demo",
        gates=[],
        spec_audit=sch.SpecAudit(passed=True, llm_ran=False),
    )
    tdir = pkg_mod.build_task(cand, tmp_path / "tasks")
    ok, findings = val_mod.lint_task(tdir, runner="harbor")
    assert ok, findings

    # Corrupt task.toml -> real harbor lint must reject
    (tdir / "task.toml").write_text("not = [valid toml", encoding="utf-8")
    ok_bad, findings_bad = val_mod.lint_task(tdir, runner="harbor")
    assert not ok_bad and findings_bad


def test_rendered_test_sh_syntax_and_trap_with_real_bash():
    bash = _find_bash()
    if bash is None:
        pytest.skip("bash not available")
    script = pkg_mod.render_test_sh("test_forge_demo")
    proc = subprocess.run([bash, "-n", "-s"], input=script.encode("utf-8"), capture_output=True)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")


# ------------------------------------------------------------------ full isolated E2E pipeline (Stages 1-7)
def test_end_to_end_pipeline_stages_1_to_7_isolated(tmp_path, monkeypatch):
    """Run all 7 stages + report in an isolated workspace with real git, pytest, AST mutation, and Harbor lint."""
    ws = tmp_path / "ws"
    repo = tmp_path / "mini_click"
    sha = _init_mini_click_repo(repo)
    monkeypatch.setattr(sch, "CLICK_SHA", sha)
    monkeypatch.setattr(prof_mod, "CLICK_SHA", sha)
    monkeypatch.setattr(plan_mod, "CLICK_SHA", sha)
    monkeypatch.setattr(syn_mod, "CLICK_SHA", sha)
    monkeypatch.setattr(pkg_mod, "CLICK_SHA", sha)
    monkeypatch.setattr(rep_mod, "CLICK_SHA", sha)
    # Tag 8.5.1 pointing to sha
    sch.run(["git", "tag", "-a", "8.5.1", "-m", "v8.5.1"], cwd=repo, check=True)

    # Pre-create fast venv pointing to current interpreter (with pytest & pytest-json-report already installed)
    # Use sys.executable directly via monkeypatch on ensure_venv so we don't pip-install inside tmp_path
    py = Path(sys.executable)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda r, v: py)

    # Stage 1: Profile (2 runs for speed)
    prof = prof_mod.profile(repo, ws / "artifacts", runs=2)
    assert prof.commit_ok and prof.tag_peels_to_sha and prof.deterministic
    assert prof.p2p_universe == ["tests/test_testing.py::test_make_str"]
    assert (ws / "artifacts" / "profile.json").is_file()

    # Prepare 5-axis proposals for Stage 2 with distinct public symbols per axis
    proposals = []
    for axis in sch.AXES:
        slug = f"feat-{axis.replace('_', '-')}"
        api_for_axis = (
            API
            if axis == "types"
            else [
                sch.PublicApi(
                    module="click.utils",
                    qualname=f"helper_{axis}",
                    change="add",
                    signature=f"def helper_{axis}(x)",
                    summary=f"helper for {axis}",
                )
            ]
        )
        proposals.append(
            sch.FeatureProposal(
                id=slug,
                axis=axis,  # type: ignore[arg-type]
                title=f"Truncate helper {axis}",
                summary="Adds helper",
                behaviors=["Returns short text unchanged", "Truncates with placeholder", "Raises ValueError if narrow"],
                public_api=api_for_axis,
                target_files=["src/click/utils.py"],
                novelty_keywords=[f"truncate {axis}"],
                est_loc=15,
            )
        )

    # Stub LLM responses for Stage 2 (plan), Stage 3 (specify), Stage 4 (synthesize + spec-audit)
    def fake_complete_json(system, user, model_cls, *, stage, task_id=None, **kwargs):
        if stage == "plan":
            return model_cls(proposals=proposals)
        if stage == "specify":
            return model_cls(instruction_md=INSTRUCTION)
        if stage == "synthesize":
            return sch.EditSet(
                source_edits=[EDIT],
                test_content=TESTS,
                f2p=[
                    "test_short_text_unchanged",
                    "test_long_text_default_placeholder",
                    "test_custom_and_empty_placeholder",
                    "test_width_equal_to_placeholder",
                    "test_width_too_small_raises",
                ],
                notes="clean edit set",
            )
        if stage == "spec-audit":
            return model_cls(
                items=[
                    sch.SpecAuditItem(test=name, derivable=True)
                    for name in [
                        "test_short_text_unchanged",
                        "test_long_text_default_placeholder",
                        "test_custom_and_empty_placeholder",
                        "test_width_equal_to_placeholder",
                        "test_width_too_small_raises",
                    ]
                ]
            )
        raise AssertionError(f"unexpected stage {stage}")

    monkeypatch.setattr(plan_mod, "complete_json", fake_complete_json)
    monkeypatch.setattr(spec_mod, "complete_json", fake_complete_json)
    monkeypatch.setattr(syn_mod, "complete_json", fake_complete_json)

    # Stage 2: Plan (allow_no_main=True since mini local repo has no origin/main)
    pl = plan_mod.plan(repo, prof, ws / "artifacts", allow_no_main=True)
    assert len(pl.selected) == 5
    assert (ws / "artifacts" / "plan.json").is_file()

    # Run Stages 3-7 on first selected task to test full artifact chain + validation + mutation + report
    tid = pl.selected[0]
    prop = next(p for p in pl.proposals if p.id == tid)

    # Stage 3: Specify
    spec = spec_mod.generate_spec(prop, prof, ws / "artifacts")
    assert spec.lint.passed and (ws / "artifacts" / "specs" / f"{tid}.json").is_file()

    # Stage 4: Synthesize
    cand = syn_mod.synthesize(spec, prof, repo, ws / "artifacts", py)
    assert cand.spec_audit.passed and all(g.passed for g in cand.gates)
    assert (ws / "artifacts" / "candidates" / tid / "candidate.json").is_file()
    assert (ws / "artifacts" / "candidates" / tid / "solution.patch").is_file()

    # Stage 5: Package
    tdir = pkg_mod.build_task(cand, ws / "tasks")
    assert (tdir / "task.toml").is_file() and (tdir / "solution" / "solve.sh").is_file()

    # Stage 6: Validate (local runner — Docker unavailable in test env)
    cand2, vrep = val_mod.validate(cand, prof, repo, ws / "artifacts", ws / "tasks", ws / "evidence", py, runner="local")
    assert vrep.passed
    assert vrep.attempts[-1].nop_reward == 0.0
    assert vrep.attempts[-1].oracle_reward == 1.0
    assert (ws / "evidence" / tid / "validation.json").is_file()

    # Stage 7: Mutate (local runner)
    mrep = mut_mod.mutate(cand2, prof, repo, ws / "artifacts", ws / "tasks", ws / "evidence", py, n=3, runner="local")
    assert mrep.evaluated == 3 and mrep.passed and mrep.kill_rate >= 2 / 3
    assert (ws / "evidence" / tid / "mutation.json").is_file()

    # Final Report: local-only runner must NOT be marked certified
    summary = rep_mod.export(ws)
    assert summary["certified"] == []
    assert len(summary["tasks"]) == 1
    assert summary["tasks"][0]["validation_passed"] is True
    assert summary["tasks"][0]["mutation_passed"] is True
    assert (ws / "evidence" / "summary.json").is_file()
    assert (ws / "evidence" / "EVIDENCE.md").is_file()


def test_validator_self_healing_repair_loop_and_repeat_idempotency(tmp_path, monkeypatch):
    """Verify Stage 6 failure feeds back into synthesizer.repair and recovers on iteration 2."""
    ws = tmp_path / "ws"
    repo = tmp_path / "mini_click"
    sha = _init_mini_click_repo(repo)
    monkeypatch.setattr(sch, "CLICK_SHA", sha)
    monkeypatch.setattr(prof_mod, "CLICK_SHA", sha)
    monkeypatch.setattr(syn_mod, "CLICK_SHA", sha)
    monkeypatch.setattr(pkg_mod, "CLICK_SHA", sha)
    sch.run(["git", "tag", "-a", "8.5.1", "-m", "v8.5.1"], cwd=repo, check=True)
    py = Path(sys.executable)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda r, v: py)

    prof = prof_mod.profile(repo, ws / "artifacts", runs=1)
    spec = sch.TaskSpec(
        task_id="repair-demo",
        axis="termui_testing",
        title="Repair demo",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["b1", "b2", "b3"],
        lint=sch.LintResult(passed=True),
    )

    broken_cand = sch.Candidate(
        task_id="repair-demo",
        spec=spec,
        edit_set=sch.EditSet(source_edits=[EDIT], test_content=TESTS, f2p=["test_short_text_unchanged"]),
        patch="diff --git a/src/click/utils.py b/src/click/utils.py\n",  # empty / non-applicable patch
        f2p=["tests/test_forge_repair_demo.py::test_short_text_unchanged"],
        p2p=prof.p2p_universe,
        test_module="test_forge_repair_demo",
        gates=[],
        spec_audit=sch.SpecAudit(passed=True, llm_ran=False),
    )

    def fake_repair(cand, digest, profile, repo_p, arts_p, py_p):
        patch, f2p, p2p, gates, msgs = syn_mod.evaluate_edit_set(
            spec,
            sch.EditSet(
                source_edits=[EDIT],
                test_content=TESTS,
                f2p=[
                    "test_short_text_unchanged",
                    "test_long_text_default_placeholder",
                    "test_custom_and_empty_placeholder",
                    "test_width_equal_to_placeholder",
                    "test_width_too_small_raises",
                ],
            ),
            profile,
            repo_p,
            arts_p,
            py_p,
        )
        return cand.model_copy(update={"patch": patch, "f2p": f2p, "p2p": p2p, "gates": gates, "attempts": 2})

    monkeypatch.setattr(val_mod, "repair", fake_repair)
    # Avoid apply_patch failure on broken_cand by making local_trial return oracle=0.0 on iter 1
    orig_local = val_mod.local_trial
    calls = {"n": 0}

    def wrapped_local(cand, agent, profile, repo_p, arts_p, py_p):
        calls["n"] += 1
        if calls["n"] <= 2 and agent == "oracle":
            return 0.0, "broken patch"
        return orig_local(cand, agent, profile, repo_p, arts_p, py_p)

    monkeypatch.setattr(val_mod, "local_trial", wrapped_local)

    cand_out, vrep = val_mod.validate(broken_cand, prof, repo, ws / "artifacts", ws / "tasks", ws / "evidence", py, runner="local")
    assert vrep.passed
    assert len(vrep.attempts) == 2
    assert vrep.attempts[0].passed is False and "synthesizer.repair" in vrep.attempts[0].repaired_with
    assert vrep.attempts[1].passed is True

    # Repeated execution overwrites cleanly without stale errors
    _, vrep2 = val_mod.validate(cand_out, prof, repo, ws / "artifacts", ws / "tasks", ws / "evidence", py, runner="local")
    assert vrep2.passed and len(vrep2.attempts) == 1


# ------------------------------------------------------------------ real pallets/click isolated pipeline test
@pytest.mark.skipif(not (ROOT / "click-base" / ".git").exists(), reason="needs local click-base clone")
def test_real_click_isolated_stages_1_4_5_6_7_report(tmp_path):
    """Execute real Stage 1 (1 run) + Stages 4, 5, 6, 7, report against real pallets/click 8.5.1 in tmp_path."""
    repo = ROOT / "click-base"
    arts = tmp_path / "artifacts"
    tasks_dir = tmp_path / "tasks"
    ev = tmp_path / "evidence"
    py = prof_mod.ensure_venv(repo, ROOT / "artifacts" / "venv")

    prof = prof_mod.profile(repo, arts, runs=1)
    assert prof.commit_ok and prof.tag_peels_to_sha and prof.worktree_clean
    assert len(prof.p2p_universe) > 2000

    spec = sch.TaskSpec(
        task_id="real-click-truncate",
        axis="termui_testing",
        title="truncate_text helper",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["a", "b", "c"],
        lint=sch.LintResult(passed=True),
    )
    es = sch.EditSet(
        source_edits=[EDIT],
        test_content=TESTS,
        f2p=[
            "test_short_text_unchanged",
            "test_long_text_default_placeholder",
            "test_custom_and_empty_placeholder",
            "test_width_equal_to_placeholder",
            "test_width_too_small_raises",
        ],
    )
    patch, f2p, p2p, gates, msgs = syn_mod.evaluate_edit_set(spec, es, prof, repo, arts, py)
    assert all(g.passed for g in gates)
    cand = sch.Candidate(
        task_id=spec.task_id,
        spec=spec,
        edit_set=es,
        patch=patch,
        f2p=f2p,
        p2p=p2p,
        test_module="test_forge_real_click_truncate",
        gates=gates,
        spec_audit=sch.SpecAudit(passed=True, llm_ran=False),
        nop_failure_summaries=msgs,
    )
    syn_mod.save_candidate(cand, arts)

    cand, vrep = val_mod.validate(cand, prof, repo, arts, tasks_dir, ev, py, runner="local")
    assert vrep.passed and vrep.attempts[-1].nop_reward == 0.0 and vrep.attempts[-1].oracle_reward == 1.0

    mrep = mut_mod.mutate(cand, prof, repo, arts, tasks_dir, ev, py, n=3, runner="local")
    assert mrep.evaluated == 3 and mrep.passed and mrep.kill_rate >= 2 / 3

    summary = rep_mod.export(tmp_path)
    assert summary["certified"] == []
    assert len(summary["tasks"]) == 1
    assert summary["tasks"][0]["validation_passed"] is True
    assert summary["tasks"][0]["mutation_passed"] is True
