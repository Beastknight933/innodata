"""Regression tests for ForgeBench / Innodata recovery (Phases 4-5).

Covers all identified regressions (R1-R4) and verification gaps without weakening assertions.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from factory import cli as cli_mod
from factory import llm as llm_mod
from factory import mutator as mut_mod
from factory import planner as plan_mod
from factory import profiler as prof_mod
from factory import reporter as rep_mod
from factory import specifier as spec_mod
from factory import synthesizer as syn
from factory import validator as val_mod
from factory.packager import build_task, grade_py, render_test_sh
from factory.schemas import (
    CLICK_SHA,
    Candidate,
    EditOp,
    EditSet,
    FeatureProposal,
    GateResult,
    LintResult,
    MutationReport,
    MutantResult,
    Plan,
    ProfileReport,
    PublicApi,
    SpecAudit,
    TaskSpec,
    ValidationAttempt,
    ValidationReport,
    dump_json,
    load_json,
)


API = [
    PublicApi(
        module="click.utils",
        qualname="truncate_text",
        change="add",
        signature="def truncate_text(text, width, *, placeholder='...')",
        summary="shorten text",
    )
]

INSTRUCTION = """Add a text helper named `truncate_text` to `click.utils`.

## Interface

```python
def truncate_text(text: str, width: int, *, placeholder: str = "...") -> str: ...
```

## Behaviour

1. If `len(text) <= width` the text is returned unchanged.
2. Otherwise the result has exactly `width` characters: a prefix of `text` followed by `placeholder`.
3. `placeholder` may be any string, including the empty string.

## Errors and edge cases

4. If `width` is smaller than `len(placeholder)`, `ValueError` is raised with the message
   `width must be at least the length of the placeholder`.
5. A width equal to `len(placeholder)` on a long text returns just the placeholder.

## Examples

`truncate_text("abcdefghij", 6)` returns `"abc..."`. `truncate_text("abc", 6)` returns `"abc"`.
Existing behaviour of every other Click function is unchanged by this addition to the library.
"""

TESTS = '''import pytest


def test_short_text_unchanged():
    from click.utils import truncate_text

    assert truncate_text("abc", 6) == "abc"


def test_long_text_default_placeholder():
    from click.utils import truncate_text

    assert truncate_text("abcdefghij", 6) == "abc..."


def test_custom_and_empty_placeholder():
    from click.utils import truncate_text

    assert truncate_text("abcdefghij", 4, placeholder="~") == "abc~"
    assert truncate_text("abcdefghij", 4, placeholder="") == "abcd"


def test_width_equal_to_placeholder():
    from click.utils import truncate_text

    assert truncate_text("abcdefghij", 3) == "..."


def test_width_too_small_raises():
    from click.utils import truncate_text

    with pytest.raises(ValueError, match="width must be at least the length of the placeholder"):
        truncate_text("abcdefghij", 2)
'''

EDIT = EditOp(
    path="src/click/utils.py",
    op="search_replace",
    search="def make_str(value: t.Any) -> str:",
    replace='''def truncate_text(text: str, width: int, *, placeholder: str = "...") -> str:
    """Shorten ``text`` to at most ``width`` characters, ending in ``placeholder``."""
    if width < len(placeholder):
        raise ValueError("width must be at least the length of the placeholder")

    if len(text) <= width:
        return text

    return text[: width - len(placeholder)] + placeholder


def make_str(value: t.Any) -> str:''',
)


def _dummy_profile() -> ProfileReport:
    return ProfileReport(
        expected_sha=CLICK_SHA,
        head_sha=CLICK_SHA,
        commit_ok=True,
        tag_peels_to_sha=True,
        worktree_clean=True,
        python_version="3.12",
        pytest_version="8.4.1",
        runs=[],
        deterministic=True,
        flaky_tests=[],
        p2p_universe=[],
        exports=[],
        symbol_map={},
    )


def _make_candidate(tid: str = "task-demo") -> tuple[TaskSpec, Candidate]:
    spec = TaskSpec(
        task_id=tid,
        axis="termui_testing",
        title="Demo Task",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["b1", "b2", "b3"],
        lint=LintResult(passed=True),
    )
    mod = "test_forge_" + tid.replace("-", "_")
    es = EditSet(source_edits=[EDIT], test_content=TESTS, f2p=["test_short_text_unchanged"])
    cand = Candidate(
        task_id=tid,
        spec=spec,
        edit_set=es,
        patch="diff --git a/src/click/utils.py b/src/click/utils.py\n",
        f2p=[f"tests/{mod}.py::test_short_text_unchanged"],
        p2p=[],
        test_module=mod,
        gates=[GateResult(name="ok", passed=True)],
        spec_audit=SpecAudit(passed=True, llm_ran=False),
    )
    return spec, cand


def _find_working_bash() -> str | None:
    candidates: list[str] = []
    if os.name == "nt":
        for p in (
            r"C:\Programs\Git\bin\bash.exe",
            r"C:\Program Files\Git\bin\bash.exe",
        ):
            if Path(p).is_file():
                candidates.append(p)
    else:
        for p in ("/bin/bash", "/usr/bin/bash"):
            if Path(p).is_file():
                candidates.append(p)
    which_bash = shutil.which("bash")
    if which_bash and which_bash not in candidates:
        # Avoid Windows System32 WSL bash.exe which cannot directly execute C:/... paths with Windows python.exe.
        if not (os.name == "nt" and "system32" in which_bash.lower()):
            candidates.append(which_bash)
    for cand in candidates:
        try:
            proc = subprocess.run([cand, "-c", "exit 0"], capture_output=True, timeout=10)
            if proc.returncode == 0:
                return cand
        except OSError:
            continue
    return None


# ------------------------------------------------------------------ 1. EditOp validation (R1)
def test_reg01_edit_op_rejects_empty_search_replace():
    with pytest.raises((ValidationError, ValueError)):
        EditOp(path="src/click/core.py", op="search_replace", search="", replace="x = 1\n")
    with pytest.raises((ValidationError, ValueError)):
        EditOp(path="src/click/core.py", op="search_replace", search=None, content="x = 1\n")
    with pytest.raises((ValidationError, ValueError)):
        EditOp(path="src/click/core.py", op="search_replace", search="", replace="")
    with pytest.raises((ValidationError, ValueError)):
        EditOp(path="src/click/core.py", op="search_replace", search="x", replace=None)

    deletion = EditOp(path="src/click/core.py", op="search_replace", search="x = 1\n", replace="")
    assert deletion.op == "search_replace" and deletion.replace == ""

    created = EditOp(path="src/click/new.py", op="full_file", content="x = 1\n")
    assert created.op == "full_file" and created.content == "x = 1\n"
    empty_file = EditOp(path="src/click/new.py", op="full_file", content="")
    assert empty_file.op == "full_file" and empty_file.content == ""


# ------------------------------------------------------------------ 2. Failed & stale tasks in run-all / reporter (R2)
def test_reg02a_cmd_run_all_quarantines_failed_task_and_keeps_diagnostics(tmp_path, monkeypatch):
    prof = _dummy_profile()
    prop1 = FeatureProposal(
        id="task-one",
        axis="types",
        title="One",
        summary="s1",
        behaviors=["b1", "b2", "b3"],
        public_api=API,
        target_files=["src/click/utils.py"],
        est_loc=20,
    )
    prop2 = prop1.model_copy(update={"id": "task-two", "axis": "options", "title": "Two"})
    pl = Plan(
        base_sha=CLICK_SHA,
        main_head=CLICK_SHA,
        main_checked=True,
        proposals=[prop1, prop2],
        verdicts=[],
        selected=["task-one", "task-two"],
    )
    spec1, cand1 = _make_candidate("task-one")
    spec2, cand2 = _make_candidate("task-two")

    vrep1_fail = ValidationReport(
        task_id="task-one",
        passed=False,
        attempts=[
            ValidationAttempt(
                iteration=1,
                lint_passed=True,
                nop_reward=0.0,
                oracle_reward=0.0,
                passed=False,
                runner="harbor",
                failure_digest="oracle failed",
            )
        ],
    )
    vrep2_ok = ValidationReport(
        task_id="task-two",
        passed=True,
        attempts=[
            ValidationAttempt(
                iteration=1,
                lint_passed=True,
                nop_reward=0.0,
                oracle_reward=1.0,
                passed=True,
                runner="harbor",
            )
        ],
    )
    mrep2_ok = MutationReport(
        task_id="task-two",
        results=[],
        killed=3,
        evaluated=3,
        kill_rate=1.0,
        passed=True,
        runner="harbor",
    )

    monkeypatch.setattr(prof_mod, "profile", lambda repo, arts, runs=3: prof)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda repo, venv: Path(sys.executable))
    monkeypatch.setattr(plan_mod, "plan", lambda repo, p, arts, allow_no_main=False: pl)
    monkeypatch.setattr(spec_mod, "generate_spec", lambda prop, p, arts: spec1 if prop.id == "task-one" else spec2)
    def fake_synthesize(s, p, r, a, py):
        c = cand1 if s.task_id == "task-one" else cand2
        syn.save_candidate(c, a)
        return c

    monkeypatch.setattr(syn, "synthesize", fake_synthesize)
    monkeypatch.setattr("factory.packager.build_task", lambda c, t: build_task(c, t))

    def fake_validate(c, p, r, a, t, e, py, runner="auto"):
        rep = vrep1_fail if c.task_id == "task-one" else vrep2_ok
        dump_json(rep, e / c.task_id / "validation.json")
        return c, rep

    def fake_mutate(c, p, r, a, t, e, py, runner="auto"):
        dump_json(mrep2_ok, e / c.task_id / "mutation.json")
        return mrep2_ok

    monkeypatch.setattr(val_mod, "validate", fake_validate)
    monkeypatch.setattr(mut_mod, "mutate", fake_mutate)

    with pytest.raises(SystemExit, match="1 task failure"):
        cli_mod.main(["--root", str(tmp_path), "--repo", str(tmp_path), "run-all", "--runner", "harbor"])

    assert not (tmp_path / "tasks" / "task-one").exists()
    assert (tmp_path / "evidence" / "task-one" / "failed_task" / "task.toml").is_file()
    assert (tmp_path / "evidence" / "task-one" / "validation.json").is_file()
    assert (tmp_path / "tasks" / "task-two" / "task.toml").is_file()

    summary = json.loads((tmp_path / "evidence" / "summary.json").read_text(encoding="utf-8"))
    assert summary["certified"] == ["task-two"]
    assert [t["task_id"] for t in summary["tasks"]] == ["task-two"]


def test_reg02b_cmd_run_all_clears_stale_certified_task_on_later_failure(tmp_path, monkeypatch):
    prof = _dummy_profile()
    prop1 = FeatureProposal(
        id="task-stale",
        axis="types",
        title="Stale",
        summary="s1",
        behaviors=["b1", "b2", "b3"],
        public_api=API,
        target_files=["src/click/utils.py"],
        est_loc=20,
    )
    pl = Plan(
        base_sha=CLICK_SHA,
        main_head=CLICK_SHA,
        main_checked=True,
        proposals=[prop1],
        verdicts=[],
        selected=["task-stale"],
    )
    _, cand_stale = _make_candidate("task-stale")

    # Pre-populate a stale certified task from a previous run
    build_task(cand_stale, tmp_path / "tasks")
    dump_json(cand_stale, tmp_path / "artifacts" / "candidates" / "task-stale" / "candidate.json")
    dump_json(
        ValidationReport(
            task_id="task-stale",
            passed=True,
            attempts=[
                ValidationAttempt(
                    iteration=1, lint_passed=True, nop_reward=0.0, oracle_reward=1.0, passed=True, runner="harbor"
                )
            ],
        ),
        tmp_path / "evidence" / "task-stale" / "validation.json",
    )
    dump_json(
        MutationReport(
            task_id="task-stale",
            results=[],
            killed=3,
            evaluated=3,
            kill_rate=1.0,
            passed=True,
            runner="harbor",
        ),
        tmp_path / "evidence" / "task-stale" / "mutation.json",
    )

    monkeypatch.setattr(prof_mod, "profile", lambda repo, arts, runs=3: prof)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda repo, venv: Path(sys.executable))
    monkeypatch.setattr(plan_mod, "plan", lambda repo, p, arts, allow_no_main=False: pl)
    monkeypatch.setattr(spec_mod, "generate_spec", lambda prop, p, arts: (_ for _ in ()).throw(SystemExit("spec fail")))

    with pytest.raises(SystemExit, match="1 task failure"):
        cli_mod.main(["--root", str(tmp_path), "--repo", str(tmp_path), "run-all", "--runner", "harbor"])

    assert not (tmp_path / "tasks" / "task-stale").exists()
    assert (tmp_path / "evidence" / "task-stale" / "error.txt").is_file()
    summary = json.loads((tmp_path / "evidence" / "summary.json").read_text(encoding="utf-8"))
    assert "task-stale" not in summary["certified"]
    assert "task-stale" not in [t["task_id"] for t in summary["tasks"]]


def test_reg02c_reporter_export_rejects_failed_incomplete_and_stale_tasks(tmp_path):
    root = tmp_path / "ws"
    for tid in ("task-has-error", "task-stale-spec", "task-incomplete", "task-missing-cand", "task-valid"):
        _, cand = _make_candidate(tid)
        build_task(cand, root / "tasks")
        if tid != "task-missing-cand":
            dump_json(cand, root / "artifacts" / "candidates" / tid / "candidate.json")
        dump_json(
            ValidationReport(
                task_id=tid,
                passed=True,
                attempts=[
                    ValidationAttempt(
                        iteration=1, lint_passed=True, nop_reward=0.0, oracle_reward=1.0, passed=True, runner="harbor"
                    )
                ],
            ),
            root / "evidence" / tid / "validation.json",
        )
        if tid != "task-incomplete":
            dump_json(
                MutationReport(
                    task_id=tid,
                    results=[],
                    killed=3,
                    evaluated=3,
                    kill_rate=1.0,
                    passed=True,
                    runner="harbor",
                ),
                root / "evidence" / tid / "mutation.json",
            )

    (root / "evidence" / "task-has-error" / "error.txt").write_text("failed later\n", encoding="utf-8")
    stale_cand = load_json(Candidate, root / "artifacts" / "candidates" / "task-stale-spec" / "candidate.json")
    dump_json(
        stale_cand.model_copy(update={"f2p": ["tests/test_forge_task_stale_spec.py::test_changed"]}),
        root / "artifacts" / "candidates" / "task-stale-spec" / "candidate.json",
    )

    summary = rep_mod.export(root)
    assert summary["certified"] == ["task-valid"]


# ------------------------------------------------------------------ 3. No mutate() after failed validation/repair (R2)
def test_reg03a_cmd_run_all_never_mutates_when_initial_validation_fails(tmp_path, monkeypatch):
    prof = _dummy_profile()
    prop1 = FeatureProposal(
        id="task-one",
        axis="types",
        title="One",
        summary="s1",
        behaviors=["b1", "b2", "b3"],
        public_api=API,
        target_files=["src/click/utils.py"],
        est_loc=20,
    )
    pl = Plan(
        base_sha=CLICK_SHA,
        main_head=CLICK_SHA,
        main_checked=True,
        proposals=[prop1],
        verdicts=[],
        selected=["task-one"],
    )
    spec1, cand1 = _make_candidate("task-one")
    vrep_fail = ValidationReport(
        task_id="task-one",
        passed=False,
        attempts=[
            ValidationAttempt(
                iteration=1, lint_passed=True, nop_reward=0.0, oracle_reward=0.0, passed=False, runner="local"
            )
        ],
    )
    mutate_calls: list[str] = []

    monkeypatch.setattr(prof_mod, "profile", lambda repo, arts, runs=3: prof)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda repo, venv: Path(sys.executable))
    monkeypatch.setattr(plan_mod, "plan", lambda repo, p, arts, allow_no_main=False: pl)
    monkeypatch.setattr(spec_mod, "generate_spec", lambda prop, p, arts: spec1)
    monkeypatch.setattr(syn, "synthesize", lambda s, p, r, a, py: cand1)
    monkeypatch.setattr("factory.packager.build_task", lambda c, t: build_task(c, t))
    monkeypatch.setattr(val_mod, "validate", lambda c, p, r, a, t, e, py, runner="auto": (c, vrep_fail))
    monkeypatch.setattr(
        mut_mod,
        "mutate",
        lambda c, p, r, a, t, e, py, runner="auto": mutate_calls.append(c.task_id) or None,
    )

    with pytest.raises(SystemExit, match="1 task failure"):
        cli_mod.main(["--root", str(tmp_path), "--repo", str(tmp_path), "run-all", "--runner", "local"])

    assert mutate_calls == []
    assert not (tmp_path / "tasks" / "task-one").exists()


def test_reg03b_cmd_run_all_never_mutates_after_failed_repair_validation(tmp_path, monkeypatch):
    prof = _dummy_profile()
    prop1 = FeatureProposal(
        id="task-one",
        axis="types",
        title="One",
        summary="s1",
        behaviors=["b1", "b2", "b3"],
        public_api=API,
        target_files=["src/click/utils.py"],
        est_loc=20,
    )
    pl = Plan(
        base_sha=CLICK_SHA,
        main_head=CLICK_SHA,
        main_checked=True,
        proposals=[prop1],
        verdicts=[],
        selected=["task-one"],
    )
    spec1, cand1 = _make_candidate("task-one")
    vrep_ok = ValidationReport(
        task_id="task-one",
        passed=True,
        attempts=[
            ValidationAttempt(
                iteration=1, lint_passed=True, nop_reward=0.0, oracle_reward=1.0, passed=True, runner="local"
            )
        ],
    )
    vrep_fail = ValidationReport(
        task_id="task-one",
        passed=False,
        attempts=[
            ValidationAttempt(
                iteration=1, lint_passed=True, nop_reward=0.0, oracle_reward=0.0, passed=False, runner="local"
            )
        ],
    )
    mrep_fail = MutationReport(
        task_id="task-one", results=[], killed=0, evaluated=3, kill_rate=0.0, passed=False, runner="local"
    )
    val_calls: list[int] = []
    mutate_calls: list[int] = []

    def fake_validate(c, p, r, a, t, e, py, runner="auto"):
        val_calls.append(len(val_calls) + 1)
        return c, (vrep_ok if len(val_calls) == 1 else vrep_fail)

    def fake_mutate(c, p, r, a, t, e, py, runner="auto"):
        mutate_calls.append(len(mutate_calls) + 1)
        return mrep_fail

    monkeypatch.setattr(prof_mod, "profile", lambda repo, arts, runs=3: prof)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda repo, venv: Path(sys.executable))
    monkeypatch.setattr(plan_mod, "plan", lambda repo, p, arts, allow_no_main=False: pl)
    monkeypatch.setattr(spec_mod, "generate_spec", lambda prop, p, arts: spec1)
    monkeypatch.setattr(syn, "synthesize", lambda s, p, r, a, py: cand1)
    monkeypatch.setattr(syn, "repair", lambda c, d, p, r, a, py: c)
    monkeypatch.setattr("factory.packager.build_task", lambda c, t: build_task(c, t))
    monkeypatch.setattr(val_mod, "validate", fake_validate)
    monkeypatch.setattr(mut_mod, "mutate", fake_mutate)

    with pytest.raises(SystemExit, match="1 task failure"):
        cli_mod.main(["--root", str(tmp_path), "--repo", str(tmp_path), "run-all", "--runner", "local"])

    assert len(val_calls) == 2
    assert len(mutate_calls) == 1
    assert not (tmp_path / "tasks" / "task-one").exists()


# ------------------------------------------------------------------ 4-7. LLM reliability (R3)
def test_reg04_explicit_forgebench_model_is_respected(tmp_path, monkeypatch):
    class ServiceUnavailableError(Exception):
        status_code = 503

    for pinned in ("gemini/gemini-2.5-pro", "gemini/gemini-3-flash-preview"):
        calls: list[str] = []

        def fake_completion(**kwargs):
            calls.append(kwargs["model"])
            raise ServiceUnavailableError("503 overloaded")

        fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: False)
        monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
        monkeypatch.setenv("GEMINI_API_KEY", "dummy-secret")
        monkeypatch.setenv("FORGEBENCH_MODEL", pinned)
        monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
        llm_mod.set_log_dir(tmp_path / "evidence")

        with pytest.raises((ServiceUnavailableError, llm_mod.LLMError)):
            llm_mod.complete_json("sys", "usr", LintResult, stage="pin-test", task_id="t1")

        assert set(calls) == {pinned}


def test_reg05_gemini_failover_handles_model_not_found_and_logs(tmp_path, monkeypatch):
    class NotFoundError(Exception):
        status_code = 404

    class BadRequestError(Exception):
        status_code = 400

    calls: list[str] = []

    def fake_completion(**kwargs):
        m = kwargs["model"]
        calls.append(m)
        if m == "gemini/gemini-3-flash-preview":
            raise NotFoundError("models/gemini-3-flash-preview is not found for API version v1beta")
        if m == "gemini/gemini-3.6-flash":
            raise BadRequestError("Model models/gemini-3.6-flash does not exist")
        if m in ("gemini/gemini-3.5-flash", "gemini/gemini-3.7-flash"):
            raise NotFoundError(f"models/{m} not found")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"passed": true, "violations": []}'))],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=4),
        )

    fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: False)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-token-value")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
    llm_mod.set_log_dir(tmp_path / "evidence")

    res = llm_mod.complete_json("sys", "usr", LintResult, stage="failover-404", task_id="t1")
    assert res.passed is True
    assert calls == [
        "gemini/gemini-3-flash-preview",
        "gemini/gemini-3.6-flash",
        "gemini/gemini-3.5-flash",
        "gemini/gemini-3.7-flash",
        "gemini/gemini-2.5-pro",
    ]
    log_lines = [
        json.loads(line)
        for line in (tmp_path / "evidence" / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    raw_log = (tmp_path / "evidence" / "llm_calls.jsonl").read_text(encoding="utf-8")
    assert "super-secret-token-value" not in raw_log
    assert log_lines[-1]["selected_model"] == "gemini/gemini-3-flash-preview"
    assert log_lines[-1]["model"] == "gemini/gemini-2.5-pro"
    assert log_lines[-1]["fallback_reason"]
    assert log_lines[-1]["attempt_count"] == 5


@pytest.mark.parametrize(
    "exc_name,status,msg",
    [
        ("AuthenticationError", 401, "API key not valid: dummy-secret-xyz"),
        ("PermissionDeniedError", 403, "Permission denied for project"),
        ("BadRequestError", 400, "Invalid JSON schema in response_format: extra forbidden"),
    ],
)
def test_reg06_auth_and_malformed_request_do_not_trigger_fallback(tmp_path, monkeypatch, exc_name, status, msg):
    exc_cls = type(exc_name, (Exception,), {"status_code": status})
    calls: list[str] = []

    def fake_completion(**kwargs):
        calls.append(kwargs["model"])
        raise exc_cls(msg)

    fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: False)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-secret-xyz")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
    llm_mod.set_log_dir(tmp_path / "evidence")

    with pytest.raises((exc_cls, llm_mod.LLMError)):
        llm_mod.complete_json("sys", "usr", LintResult, stage="auth-check", task_id="t1")

    assert calls == ["gemini/gemini-3-flash-preview"]
    log_path = tmp_path / "evidence" / "llm_calls.jsonl"
    if log_path.exists():
        assert "dummy-secret-xyz" not in log_path.read_text(encoding="utf-8")


def test_reg07_retry_and_fallback_obey_strict_global_api_budget(tmp_path, monkeypatch):
    class ServiceUnavailableError(Exception):
        status_code = 503

    calls: list[str] = []

    def all_503(**kwargs):
        calls.append(kwargs["model"])
        raise ServiceUnavailableError("503 overloaded")

    fake_litellm = SimpleNamespace(completion=all_503, supports_response_schema=lambda model: False)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-secret")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
    llm_mod.set_log_dir(tmp_path / "evidence")

    with pytest.raises((ServiceUnavailableError, llm_mod.LLMError)):
        llm_mod.complete_json("sys", "usr", LintResult, stage="budget-503", task_id="t1")
    assert len(calls) <= 8

    # Across schema validation retries + transient failures, global total stays strictly bounded
    calls.clear()
    n = {"i": 0}

    def bad_json_then_503(**kwargs):
        calls.append(kwargs["model"])
        n["i"] += 1
        if n["i"] == 3:
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"wrong": 1}'))],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
            )
        raise ServiceUnavailableError("503 overloaded")

    fake_litellm.completion = bad_json_then_503
    with pytest.raises((ServiceUnavailableError, llm_mod.LLMError)):
        llm_mod.complete_json("sys", "usr", LintResult, stage="budget-global", task_id="t2", max_attempts=3)
    assert len(calls) <= 10


def test_reg07b_extract_json_ignores_prose_braces():
    text = 'Summary {see notes} below:\n{"passed": true, "violations": []}\nTrailing {ok}.'
    assert llm_mod.extract_json(text) == {"passed": True, "violations": []}


# ------------------------------------------------------------------ 8-10. Validator lint & history preservation (R4)
def test_reg08_local_lint_detects_missing_feature_test_module(tmp_path):
    _, cand = _make_candidate("lint-mod")
    task_dir = build_task(cand, tmp_path / "tasks")
    assert val_mod._local_lint_task(task_dir)[0] is True

    (task_dir / "tests" / f"{cand.test_module}.py").unlink()
    ok, findings = val_mod._local_lint_task(task_dir)
    assert ok is False
    assert any("test" in f.lower() for f in findings)


def test_reg09_local_lint_validates_task_toml_against_task_config(tmp_path):
    TaskConfig = pytest.importorskip("harbor.models.task.config").TaskConfig
    assert TaskConfig is not None

    _, cand = _make_candidate("lint-toml")
    task_dir = build_task(cand, tmp_path / "tasks")
    (task_dir / "task.toml").write_text(
        'schema_version = "1.4"\n[task]\nname = "bad"\n[verifier]\ntimeout_sec = "not-a-float"\n',
        encoding="utf-8",
        newline="\n",
    )
    ok, findings = val_mod._local_lint_task(task_dir)
    assert ok is False
    assert any("task.toml" in f.lower() or "taskconfig" in f.lower() or "timeout" in f.lower() for f in findings)


def test_reg10_validation_history_preserved_when_repair_raises_system_exit(tmp_path, monkeypatch):
    prof = _dummy_profile()
    _, cand = _make_candidate("hist-keep")
    arts = tmp_path / "artifacts"
    tasks_dir = tmp_path / "tasks"
    evidence = tmp_path / "evidence"

    def fake_local_trial(c, agent, p, r, a, py):
        if agent == "nop":
            return 0.0, ""
        return 0.0, "oracle failed on test_short_text_unchanged"

    monkeypatch.setattr(val_mod, "local_trial", fake_local_trial)
    monkeypatch.setattr(val_mod, "repair", lambda *args, **kwargs: (_ for _ in ()).throw(SystemExit("repair failed")))

    with pytest.raises(SystemExit, match="repair failed"):
        val_mod.validate(cand, prof, tmp_path, arts, tasks_dir, evidence, Path(sys.executable), max_iter=3, runner="local")

    vpath = evidence / "hist-keep" / "validation.json"
    assert vpath.is_file()
    rep = load_json(ValidationReport, vpath)
    assert rep.passed is False
    assert len(rep.attempts) == 1
    assert rep.attempts[0].iteration == 1
    assert rep.attempts[0].nop_reward == 0.0
    assert rep.attempts[0].oracle_reward == 0.0
    assert "oracle failed" in rep.attempts[0].failure_digest


# ------------------------------------------------------------------ 11. grade.py & bash test.sh execution
def test_reg11a_grade_py_actual_subprocess_execution(tmp_path):
    gpath = tmp_path / "grade.py"
    gpath.write_text(grade_py(), encoding="utf-8", newline="\n")
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(
        json.dumps({"fail_to_pass": ["f1", "f2"], "pass_to_pass": ["p1", "p2"]}),
        encoding="utf-8",
    )
    rep_path = tmp_path / "report.json"

    def run_grade(tests_payload: list[dict] | None) -> str:
        if tests_payload is None:
            rep_path.write_text("{broken json", encoding="utf-8")
        else:
            rep_path.write_text(json.dumps({"tests": tests_payload}), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(gpath), str(rep_path), str(spec_path)], capture_output=True, text=True, check=True)
        return proc.stdout.strip()

    assert run_grade([{"nodeid": k, "outcome": "passed"} for k in ("f1", "f2", "p1", "p2")]) == "1.0"
    assert run_grade(
        [
            {"nodeid": "f1", "outcome": "passed"},
            {"nodeid": "f2", "outcome": "failed"},
            {"nodeid": "p1", "outcome": "passed"},
            {"nodeid": "p2", "outcome": "passed"},
        ]
    ) == "0.5"
    assert run_grade(
        [
            {"nodeid": "f1", "outcome": "passed"},
            {"nodeid": "f2", "outcome": "passed"},
            {"nodeid": "p1", "outcome": "failed"},
            {"nodeid": "p2", "outcome": "passed"},
        ]
    ) == "0.0"
    assert run_grade(None) == "0.0"


def test_reg11b_bash_test_sh_and_grade_py_actual_execution(tmp_path):
    bash = _find_working_bash()
    if bash is None:
        pytest.skip("no executable bash binary available in current environment")

    app_dir = tmp_path / "app"
    (app_dir / "tests").mkdir(parents=True)
    (app_dir / "tests" / "test_existing.py").write_text("def test_p2p():\n    assert True\n", encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q"], cwd=app_dir, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=app_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=app_dir, check=True)
    subprocess.run(["git", "add", "."], cwd=app_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=app_dir, check=True)
    base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=app_dir, capture_output=True, text=True, check=True).stdout.strip()

    tests_dir = tmp_path / "tests_mount"
    tests_dir.mkdir()
    log_dir = tmp_path / "logs_verifier"
    (tests_dir / "grade.py").write_text(grade_py(), encoding="utf-8", newline="\n")
    (tests_dir / "test_forge_demo.py").write_text(
        "def test_f1():\n    assert True\n\ndef test_f2():\n    assert True\n",
        encoding="utf-8",
        newline="\n",
    )
    (tests_dir / "spec.json").write_text(
        json.dumps(
            {
                "fail_to_pass": [
                    "tests/test_forge_demo.py::test_f1",
                    "tests/test_forge_demo.py::test_f2",
                ],
                "pass_to_pass": ["tests/test_existing.py::test_p2p"],
            }
        ),
        encoding="utf-8",
        newline="\n",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Provide a `python` command on PATH backed by sys.executable (and pytest/pytest-json-report from .venv if needed).
    venv_sp = Path(__file__).resolve().parent.parent / ".venv" / "Lib" / "site-packages"
    py_env_extra = {}
    if venv_sp.is_dir():
        existing_pp = os.environ.get("PYTHONPATH", "")
        py_env_extra["PYTHONPATH"] = f"{venv_sp}{os.pathsep}{existing_pp}" if existing_pp else str(venv_sp)
    py_shim = bin_dir / "python"
    py_shim.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    py_shim.chmod(0o755)

    # Adapt only container mount paths & pinned SHA so test.sh runs directly on temp workspace
    raw_sh = render_test_sh("test_forge_demo")
    adapted = (
        raw_sh.replace("/logs/verifier", log_dir.as_posix())
        .replace("/app", app_dir.as_posix())
        .replace("/tests", tests_dir.as_posix())
        .replace(CLICK_SHA, base_sha)
    )
    sh_path = tmp_path / "test.sh"
    sh_path.write_text(adapted, encoding="utf-8", newline="\n")
    sh_path.chmod(0o755)

    # Tamper with tests/ before running verifier
    (app_dir / "tests" / "test_existing.py").write_text("def test_p2p():\n    assert False\n", encoding="utf-8", newline="\n")
    (app_dir / "tests" / "rogue.py").write_text("assert False\n", encoding="utf-8", newline="\n")

    env = {**os.environ, **py_env_extra, "PATH": f"{str(bin_dir)}{os.pathsep}{os.environ.get('PATH', '')}"}
    proc = subprocess.run([bash, sh_path.as_posix()], env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr + "\n" + (log_dir / "pytest-stdout.txt").read_text(encoding="utf-8", errors="replace")
    assert (log_dir / "reward.txt").read_text(encoding="utf-8").strip() == "1.0"
    assert "assert True" in (app_dir / "tests" / "test_existing.py").read_text(encoding="utf-8")
    assert not (app_dir / "tests" / "rogue.py").exists()

    # Partial F2P (1/2) -> 0.5
    (tests_dir / "test_forge_demo.py").write_text(
        "def test_f1():\n    assert True\n\ndef test_f2():\n    assert False\n",
        encoding="utf-8",
        newline="\n",
    )
    proc = subprocess.run([bash, sh_path.as_posix()], env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0
    assert (log_dir / "reward.txt").read_text(encoding="utf-8").strip() == "0.5"

    # Single P2P regression -> 0.0 even when all F2P pass
    (tests_dir / "test_forge_demo.py").write_text(
        "def test_f1():\n    assert True\n\ndef test_f2():\n    assert True\n",
        encoding="utf-8",
        newline="\n",
    )
    (app_dir / "tests" / "test_existing.py").write_text("def test_p2p():\n    assert False\n", encoding="utf-8", newline="\n")
    subprocess.run(["git", "add", "tests/test_existing.py"], cwd=app_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "break p2p"], cwd=app_dir, check=True)
    broken_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=app_dir, capture_output=True, text=True, check=True).stdout.strip()
    p2p_sh = tmp_path / "p2p_test.sh"
    p2p_sh.write_text(adapted.replace(base_sha, broken_sha), encoding="utf-8", newline="\n")
    proc = subprocess.run([bash, p2p_sh.as_posix()], env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0
    assert (log_dir / "reward.txt").read_text(encoding="utf-8").strip() == "0.0"

    # SIGTERM trap -> 0.0
    sig_sh = tmp_path / "sig_test.sh"
    sig_sh.write_text(adapted.replace("python -m pytest", "kill -TERM $$; sleep 1; python -m pytest"), encoding="utf-8", newline="\n")
    subprocess.run([bash, sig_sh.as_posix()], env=env, capture_output=True, text=True, timeout=30)
    assert (log_dir / "reward.txt").read_text(encoding="utf-8").strip() == "0.0"


# ------------------------------------------------------------------ 12-16. Additional R4 verification
def test_reg12_profiler_failing_baseline_cannot_produce_deterministic_profile(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_base.py").write_text("def test_fail():\n    assert False\n", encoding="utf-8")

    monkeypatch.setattr(
        prof_mod,
        "verify_commit",
        lambda r: {"head_sha": CLICK_SHA, "commit_ok": True, "tag_peels_to_sha": True, "worktree_clean": True},
    )
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda r, v: Path(sys.executable))
    venv_sp = Path(__file__).resolve().parent.parent / ".venv" / "Lib" / "site-packages"
    if venv_sp.is_dir():
        monkeypatch.setenv("PYTHONPATH", f"{repo / 'src'}{os.pathsep}{venv_sp}")

    with pytest.raises(RuntimeError):
        prof_mod.profile(repo, tmp_path / "artifacts", runs=2)
    assert not (tmp_path / "artifacts" / "profile.json").exists()


def test_reg13_profiler_verify_commit_and_build_symbol_map(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "__init__.py").write_text("from .core import Command as Command\n", encoding="utf-8")
    (repo / "src" / "click" / "core.py").write_text(
        'CONST = 1\n\nclass Command:\n    """Cmd."""\n    def invoke(self, ctx):\n        pass\n\ndef helper(a: int) -> int:\n    return a\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    subprocess.run(["git", "tag", "-a", "8.5.1", "-m", "release"], cwd=repo, check=True)

    info = prof_mod.verify_commit(repo)
    assert info["worktree_clean"] is True
    assert info["head_sha"]

    sym_map, exports = prof_mod.build_symbol_map(repo)
    assert exports == ["Command"]
    names = {s.qualname for s in sym_map["click.core"]}
    assert {"CONST", "Command", "Command.invoke", "helper"} <= names


def test_reg14_synthesizer_api_conformance_and_nested_module_imports(tmp_path):
    tree = tmp_path / "tree"
    (tree / "src" / "click").mkdir(parents=True)
    (tree / "src" / "click" / "__init__.py").write_text("", encoding="utf-8")
    (tree / "src" / "click" / "utils.py").write_text(
        "def add_fn(a, b, *, c=1):\n    return a\n\nclass Box:\n    def __init__(self, width, height=1):\n        pass\n",
        encoding="utf-8",
    )
    ok_api = [
        PublicApi(module="click.utils", qualname="add_fn", change="add", signature="def add_fn(a, b, *, c=1)", summary="ok"),
        PublicApi(module="click.utils", qualname="Box", change="add", signature="class Box(width, height=1)", summary="ok"),
    ]
    assert syn.api_conformance(Path(sys.executable), tree, ok_api) == []

    bad_api = [
        PublicApi(module="click.utils", qualname="add_fn", change="add", signature="def add_fn(b, a, *, c=1)", summary="bad"),
        PublicApi(module="click.utils", qualname="Box", change="modify", signature="class Box(width, depth=2)", summary="bad"),
    ]
    errs = syn.api_conformance(Path(sys.executable), tree, bad_api)
    assert len(errs) == 2

    prof = ProfileReport.model_construct(symbol_map={"click.utils": []}, exports=[])
    conditional_import = (
        "if True:\n    from click.utils import add_fn\n\n"
        "def test_1(): assert True\ndef test_2(): assert True\n"
        "def test_3(): assert True\ndef test_4(): assert True\n"
    )
    probs = syn.check_test_file(conditional_import, prof, ok_api[:1])
    assert any("INSIDE test functions" in p for p in probs)


def test_reg15_validator_local_repair_loop_and_corrupted_reward(tmp_path, monkeypatch):
    prof = _dummy_profile()
    _, cand = _make_candidate("val-repair")
    arts = tmp_path / "artifacts"
    tasks_dir = tmp_path / "tasks"
    evidence = tmp_path / "evidence"

    step = {"i": 0}

    def fake_local_trial(c, agent, p, r, a, py):
        if agent == "nop":
            return 0.0, ""
        step["i"] += 1
        return (0.0, "oracle failed") if step["i"] == 1 else (1.0, "")

    monkeypatch.setattr(val_mod, "local_trial", fake_local_trial)
    monkeypatch.setattr(val_mod, "repair", lambda c, d, p, r, a, py: c.model_copy(update={"attempts": 2}))

    repaired, rep = val_mod.validate(
        cand, prof, tmp_path, arts, tasks_dir, evidence, Path(sys.executable), max_iter=3, runner="local"
    )
    assert rep.passed is True
    assert len(rep.attempts) == 2
    assert rep.attempts[0].passed is False and "attempt 2" in rep.attempts[0].repaired_with
    assert rep.attempts[1].passed is True
    assert (evidence / "val-repair" / "validation.json").is_file()

    # Corrupted harbor reward.txt must not raise ValueError
    jobs_root = evidence / "jobs" / "val-repair"
    reward_file = jobs_root / "bad-run" / "verifier" / "reward.txt"
    reward_file.parent.mkdir(parents=True, exist_ok=True)
    reward_file.write_text("not-a-float\n", encoding="utf-8")
    monkeypatch.setattr(val_mod, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(val_mod, "rmtree_force", lambda *a, **kw: None)
    reward, digest = val_mod.harbor_trial(tasks_dir / "val-repair", "oracle", jobs_root, "bad-run")
    assert reward is None and "corrupt" in digest.lower()


def test_reg16_mutator_uses_shared_resolve_runner():
    assert getattr(mut_mod, "resolve_runner", None) is getattr(val_mod, "resolve_runner", object())
