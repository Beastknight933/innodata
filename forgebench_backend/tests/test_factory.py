"""Unit and integration tests for the ForgeBench 7-stage factory.

Offline tests require no LLM credentials or Docker daemon. Set
``FORGEBENCH_CLICK_REPO`` to a pinned clone of pallets/click with
``artifacts/profile.json`` present to also run end-to-end Click integration tests.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from factory import llm as llm_mod
from factory import planner as plan_mod
from factory import profiler as prof_mod
from factory import reporter as rep_mod
from factory import specifier as spec_mod
from factory import synthesizer as syn
from factory import validator as val_mod
from factory.mutator import added_lines, generate_mutations, select_mutants
from factory.packager import build_task, grade_py, render_test_sh, solve_sh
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
    compute_reward,
    dump_json,
    load_json,
    rmtree_force,
    run,
    venv_python,
)

ROOT = Path(__file__).resolve().parent.parent
REPO = Path(os.environ.get("FORGEBENCH_CLICK_REPO", "")) if os.environ.get("FORGEBENCH_CLICK_REPO") else None
needs_repo = pytest.mark.skipif(
    REPO is None or not (ROOT / "artifacts" / "profile.json").exists(),
    reason="needs FORGEBENCH_CLICK_REPO and artifacts/profile.json",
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


# ------------------------------------------------------------------ pure unit tests
def test_reward_contract_table():
    f2p, p2p = ["f1", "f2", "f3", "f4"], ["p1", "p2"]

    def rep(**o):
        base = {n: "passed" for n in f2p + p2p}
        base.update(o)
        return {"tests": [{"nodeid": k, "outcome": v} for k, v in base.items()]}

    assert compute_reward(rep(), f2p, p2p) == 1.0
    assert compute_reward(rep(f1="failed"), f2p, p2p) == 0.75
    assert compute_reward(rep(f1="failed", f2="failed", f3="failed", f4="failed"), f2p, p2p) == 0.0
    assert compute_reward(rep(p1="failed"), f2p, p2p) == 0.0
    assert compute_reward(rep(p2="error"), f2p, p2p) == 0.0
    assert compute_reward({"tests": []}, f2p, p2p) == 0.0
    assert compute_reward(None, f2p, p2p) == 0.0
    assert compute_reward({"no": "tests"}, f2p, p2p) == 0.0


def test_grade_py_matches_schema_function():
    ns: dict = {}
    exec(grade_py().split("def main")[0], ns)
    report = {"tests": [{"nodeid": "a", "outcome": "passed"}, {"nodeid": "b", "outcome": "failed"}]}
    for f2p, p2p in ((["a"], []), (["a", "b"], []), (["a"], ["b"])):
        assert ns["compute_reward"](report, f2p, p2p) == compute_reward(report, f2p, p2p)


def test_linter_accepts_good_statement():
    r = spec_mod.lint_instruction(INSTRUCTION, API, known_names=set())
    assert r.passed, r.violations


@pytest.mark.parametrize(
    "bad,needle",
    [
        ("See src/click/utils.py for where to put it. ", "source file"),
        ("Look at line 120. ", "line numbers"),
        ("Call `_make_helper` internally. ", "private"),
        ("You should modify the function in place. ", "which code to edit"),
        ("The hidden pytest checks this. ", "tests/grading"),
        ("diff --git a/x b/x\n", "diff"),
    ],
)
def test_linter_rejects_leaks(bad, needle):
    r = spec_mod.lint_instruction(INSTRUCTION + "\n" + bad, API)
    assert not r.passed and any(needle in v for v in r.violations), r.violations


def test_linter_rejects_code_bodies_and_missing_api():
    body = INSTRUCTION + "\n```python\ndef truncate_text(text, width):\n    return text[:width]\n```\n"
    assert any("implemented body" in v for v in spec_mod.lint_instruction(body, API).violations)
    assert any(
        "never named" in v for v in spec_mod.lint_instruction(INSTRUCTION.replace("truncate_text", "x_y"), API).violations
    )


def test_linter_patch_aware_copy_detection():
    patch = "+++ b/src/click/utils.py\n+    return text[: width - len(placeholder)] + placeholder\n"
    leaky = INSTRUCTION + "\nImplement it as return text[: width - len(placeholder)] + placeholder exactly.\n"
    r = spec_mod.lint_instruction(leaky, API, solution_patch=patch)
    assert any("copies solution code" in v for v in r.violations)


def test_test_file_rules():
    prof = ProfileReport.model_construct(symbol_map={"click.testing": []}, exports=["Command"])
    top = "from click.utils import truncate_text\n\n\ndef test_a():\n    assert truncate_text\n"
    probs = syn.check_test_file(top, prof, API)
    assert any("INSIDE test functions" in p for p in probs)
    assert any("only 1 test functions" in p for p in probs)
    assert syn.check_test_file("import time\n", prof, API)

    nested = (
        "from click import testing\n\n"
        "def test_1():\n    import socket\n    assert testing and socket\n"
        "def test_2():\n    assert True\n"
        "def test_3():\n    assert True\n"
        "def test_4():\n    assert True\n"
    )
    nested_probs = syn.check_test_file(nested, prof, API)
    assert any("forbidden module import `socket`" in p for p in nested_probs)
    assert not any("INSIDE test functions" in p for p in nested_probs)


def test_static_spec_audit_flags_unstated_literals():
    t = (
        'def test_x():\n    out = f()\n    assert out == "totally unstated text"\n'
        '    with pytest.raises(KeyError, match="nope nope"):\n        g()\n'
    )
    f = syn.static_spec_audit(INSTRUCTION, t)
    assert any("totally unstated text" in x for x in f) and any("KeyError" in x for x in f)
    assert syn.static_spec_audit(INSTRUCTION, TESTS) == []


def test_solve_sh_is_lf_and_heredoc_safe():
    s = solve_sh("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n")
    assert "\r" not in s and s.startswith("#!/bin/bash") and "<<'FORGEBENCH_PATCH_EOF'" in s
    with pytest.raises(ValueError):
        solve_sh("x\nFORGEBENCH_PATCH_EOF\n")


def test_test_sh_has_exit_trap_and_pinned_checkout():
    s = render_test_sh("test_forge_x")
    assert "trap finalize EXIT" in s and CLICK_SHA in s and "-p no:randomly -p no:cacheprovider" in s
    assert "\r" not in s
    bash = shutil.which("bash")
    if bash is not None:
        try:
            probe = subprocess.run([bash, "-c", "exit 0"], capture_output=True)
        except OSError:
            probe = None
        if probe is not None and probe.returncode == 0:
            proc = subprocess.run([bash, "-n", "-s"], input=s.encode("utf-8"), capture_output=True)
            assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")


def test_added_lines_and_mutation_generation():
    patch = (
        "--- a/src/click/utils.py\n+++ b/src/click/utils.py\n@@ -1,2 +1,6 @@\n x = 1\n"
        "+def f(a, b):\n+    if a < b:\n+        raise ValueError('bad')\n+    return a - b\n y = 2\n"
    )
    assert added_lines(patch) == {"src/click/utils.py": {2, 3, 4, 5}}
    src = "x = 1\ndef f(a, b):\n    if a < b:\n        raise ValueError('bad')\n    return a - b\ny = 2\n"
    ops = {m.operator for m in generate_mutations("src/click/utils.py", src, {2, 3, 4, 5})}
    assert {"cmp_flip", "raise_remove", "return_none", "arith_swap", "if_negate", "const_str"} <= ops
    for m in generate_mutations("src/click/utils.py", src, {2, 3, 4, 5}):
        assert m.line != 1
    a = select_mutants(generate_mutations("f", src, {3, 4, 5}), 3, "seed")
    assert a == select_mutants(generate_mutations("f", src, {3, 4, 5}), 3, "seed")
    assert len({m.operator for m in a}) == 3


def test_edit_validation_rejects_malformed():
    with pytest.raises(ValueError):
        EditOp(path="src/click/new.py", op="search_replace", search="", replace="x = 1\n")
    with pytest.raises(ValueError):
        EditOp(path="src/click/new.py", op="search_replace", search=None, content="x = 2\n")
    with pytest.raises(ValueError):
        EditOp(path="src/click/a.py", op="search_replace", search="", replace=None)
    with pytest.raises(ValueError):
        EditOp(path="src/click/a.py", op="search_replace", search="abc", replace=None)
    with pytest.raises(ValueError):
        EditOp(path="src/click/a.py", op="full_file")
    created = EditOp(path="src/click/new.py", op="full_file", content="x = 1\n")
    assert created.op == "full_file" and created.content == "x = 1\n"


def test_apply_edits_exactly_once_and_path_policy(tmp_path):
    (tmp_path / "src" / "click").mkdir(parents=True)
    f = tmp_path / "src" / "click" / "m.py"
    f.write_text("a = 1\nb = 1\n", encoding="utf-8")
    with pytest.raises(syn.EditError, match="matches 2"):
        syn.apply_edits(tmp_path, [EditOp(path="src/click/m.py", op="search_replace", search=" = 1", replace=" = 2")])
    with pytest.raises(syn.EditError, match="not found"):
        syn.apply_edits(tmp_path, [EditOp(path="src/click/m.py", op="search_replace", search="zzz", replace="y")])
    with pytest.raises(syn.EditError, match="limited"):
        syn.apply_edits(tmp_path, [EditOp(path="tests/x.py", op="full_file", content="x")])
    with pytest.raises(syn.EditError, match="escapes"):
        syn.apply_edits(tmp_path, [EditOp(path="../x.py", op="full_file", content="x")])
    syn.apply_edits(tmp_path, [EditOp(path="src/click/m.py", op="search_replace", search="a = 1", replace="a = 5")])
    assert f.read_text(encoding="utf-8") == "a = 5\nb = 1\n"


def test_venv_python_cross_platform(tmp_path):
    posix_dir = tmp_path / "posix_venv"
    (posix_dir / "bin").mkdir(parents=True)
    (posix_dir / "bin" / "python").write_text("", encoding="utf-8")
    assert venv_python(posix_dir) == posix_dir / "bin" / "python"

    win_dir = tmp_path / "win_venv"
    (win_dir / "Scripts").mkdir(parents=True)
    (win_dir / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    assert venv_python(win_dir) == win_dir / "Scripts" / "python.exe"


def test_rmtree_force_clears_readonly_files(tmp_path):
    ro_dir = tmp_path / "pack"
    ro_dir.mkdir()
    ro_file = ro_dir / "pack.idx"
    ro_file.write_bytes(b"idx")
    os.chmod(ro_file, stat.S_IREAD)
    rmtree_force(ro_dir)
    assert not ro_dir.exists()


def test_run_preserves_lf_on_stdin():
    proc = run(
        [sys.executable, "-c", "import sys; data = sys.stdin.buffer.read(); sys.stdout.write(repr(data))"],
        input_text="line1\nline2\n",
        check=True,
    )
    assert proc.stdout == "b'line1\\nline2\\n'"


def test_llm_extract_json_handles_fences_prose_and_empty():
    with pytest.raises(ValueError, match="empty"):
        llm_mod.extract_json("   ")
    assert llm_mod.extract_json('Here it is:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert llm_mod.extract_json('prefix {"k": "v"} suffix') == {"k": "v"}

    inner_fences = '```json\n{"instruction_md": "Example:\\n```python\\ndef f(): ...\\n```\\nEnd"}\n```'
    assert llm_mod.extract_json(inner_fences) == {"instruction_md": "Example:\n```python\ndef f(): ...\n```\nEnd"}

    prose_inner = 'Draft:\n```json\n{"instruction_md": "```python\\nx = 1\\n```"}\n```\nDone.'
    assert llm_mod.extract_json(prose_inner) == {"instruction_md": "```python\nx = 1\n```"}

    try:
        import json_repair  # noqa: F401
    except ImportError:
        pytest.skip("json_repair not installed")
    assert llm_mod.extract_json('{"a": 1, "b": [2,]}') == {"a": 1, "b": [2]}


def test_cli_run_all_is_error_tolerant_and_exports_evidence(tmp_path, monkeypatch):
    from factory import cli as cli_mod
    from factory import mutator as mut_mod
    from factory import profiler as prof_mod

    prof = ProfileReport(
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
    spec2 = TaskSpec(
        task_id="task-two",
        axis="options",
        title="Two",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["b1", "b2", "b3"],
        lint=LintResult(passed=True),
    )
    cand2 = Candidate(
        task_id="task-two",
        spec=spec2,
        edit_set=EditSet(source_edits=[EDIT], test_content=TESTS, f2p=["test_short_text_unchanged"]),
        patch="diff --git a/src/click/utils.py b/src/click/utils.py\n",
        f2p=["tests/test_forge_task_two.py::test_short_text_unchanged"],
        p2p=[],
        test_module="test_forge_task_two",
        gates=[GateResult(name="ok", passed=True)],
        spec_audit=SpecAudit(passed=True, llm_ran=False),
    )
    vrep2 = ValidationReport(
        task_id="task-two",
        passed=True,
        attempts=[ValidationAttempt(iteration=1, lint_passed=True, nop_reward=0.0, oracle_reward=1.0, passed=True, runner="local")],
    )
    mrep2 = MutationReport(
        task_id="task-two",
        results=[],
        killed=3,
        evaluated=3,
        kill_rate=1.0,
        passed=True,
        runner="local",
    )

    monkeypatch.setattr(prof_mod, "profile", lambda repo, arts, runs=3: prof)
    monkeypatch.setattr(prof_mod, "ensure_venv", lambda repo, venv: Path(sys.executable))
    monkeypatch.setattr(plan_mod, "plan", lambda repo, p, arts, allow_no_main=False: pl)

    def fake_gen_spec(prop, p, arts):
        if prop.id == "task-one":
            raise SystemExit("specifier failed")
        return spec2

    monkeypatch.setattr(spec_mod, "generate_spec", fake_gen_spec)
    monkeypatch.setattr(syn, "synthesize", lambda s, p, r, a, py: cand2)
    monkeypatch.setattr("factory.packager.build_task", lambda c, t: build_task(c, t))
    monkeypatch.setattr(val_mod, "validate", lambda c, p, r, a, t, e, py, runner="auto": (c, vrep2))
    monkeypatch.setattr(mut_mod, "mutate", lambda c, p, r, a, t, e, py, runner="auto": mrep2)

    with pytest.raises(SystemExit, match="1 task failure"):
        cli_mod.main(["--root", str(tmp_path), "--repo", str(tmp_path), "run-all", "--runner", "local"])

    assert (tmp_path / "evidence" / "task-one" / "error.txt").exists()
    assert (tmp_path / "evidence" / "summary.json").exists()
    summary = json.loads((tmp_path / "evidence" / "summary.json").read_text(encoding="utf-8"))
    assert len(summary["tasks"]) == 1 and summary["tasks"][0]["task_id"] == "task-two"


def test_llm_complete_json_failover_and_logging(tmp_path, monkeypatch):
    class ServiceUnavailableError(Exception):
        status_code = 503

    calls: list[str] = []

    def fake_completion(**kwargs):
        calls.append(kwargs["model"])
        if kwargs["model"] == "gemini/gemini-3-flash-preview":
            raise ServiceUnavailableError("503 overloaded")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"passed": true, "violations": []}'))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        )

    fake_litellm = SimpleNamespace(
        completion=fake_completion,
        supports_response_schema=lambda model: False,
    )
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-secret-value")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
    llm_mod.set_log_dir(tmp_path / "evidence")

    res = llm_mod.complete_json("sys", "usr", LintResult, stage="test-stage", task_id="t1")
    assert res.passed is True
    assert calls[:3] == ["gemini/gemini-3-flash-preview"] * 3
    assert calls[3] == "gemini/gemini-3.6-flash"
    log_text = (tmp_path / "evidence" / "llm_calls.jsonl").read_text(encoding="utf-8")
    assert "dummy-secret-value" not in log_text
    assert '"model": "gemini/gemini-3.6-flash"' in log_text


def test_planner_novelty_gate_and_select(tmp_path):
    repo = tmp_path / "click_mock"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "utils.py").write_text("def existing_fn():\n    pass\n", encoding="utf-8")
    (repo / "CHANGES.md").write_text("Version 8.5.1\n- Added existing_fn.\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    prof = ProfileReport.model_construct(symbol_map={}, exports=[])
    fresh = FeatureProposal(
        id="fresh-util",
        axis="termui_testing",
        title="Brand new utility",
        summary="Adds brand new helper",
        behaviors=["b1", "b2", "b3"],
        public_api=[
            PublicApi(
                module="click.utils",
                qualname="brand_new_helper",
                change="add",
                signature="def brand_new_helper(x)",
                summary="helper",
            )
        ],
        target_files=["src/click/utils.py"],
        novelty_keywords=["brand new helper"],
        est_loc=20,
    )
    verdict = plan_mod.novelty_gate(repo, prof, fresh, head, True)
    assert verdict.passed, verdict.checks

    colliding = fresh.model_copy(
        update={
            "id": "old-util",
            "public_api": [
                PublicApi(
                    module="click.utils",
                    qualname="existing_fn",
                    change="add",
                    signature="def existing_fn()",
                    summary="dup",
                )
            ],
        }
    )
    bad_verdict = plan_mod.novelty_gate(repo, prof, colliding, head, True)
    assert not bad_verdict.passed
    assert plan_mod.select([colliding, fresh], [bad_verdict, verdict]) == ["fresh-util"]


def test_packager_local_lint_and_reporter_certification(tmp_path):
    root = tmp_path / "ws"
    (root / "artifacts" / "candidates" / "demo-local").mkdir(parents=True)
    (root / "artifacts" / "candidates" / "demo-harbor").mkdir(parents=True)
    spec = TaskSpec(
        task_id="demo-local",
        axis="termui_testing",
        title="demo",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["b1", "b2", "b3"],
        lint=LintResult(passed=True),
    )
    es = EditSet(source_edits=[EDIT], test_content=TESTS, f2p=["test_short_text_unchanged"])
    cand = Candidate(
        task_id="demo-local",
        spec=spec,
        edit_set=es,
        patch="diff --git a/src/click/utils.py b/src/click/utils.py\n",
        f2p=["tests/test_forge_demo_local.py::test_short_text_unchanged"],
        p2p=["tests/test_basic.py::test_basic_functionality"],
        test_module="test_forge_demo_local",
        gates=[GateResult(name="ok", passed=True)],
        spec_audit=SpecAudit(passed=True, llm_ran=False),
    )
    task_dir = build_task(cand, root / "tasks")
    lint_ok, findings = val_mod._local_lint_task(task_dir)
    assert lint_ok, findings

    cand_harbor = cand.model_copy(update={"task_id": "demo-harbor"})
    build_task(cand_harbor, root / "tasks")

    for tid, runner in (("demo-local", "local"), ("demo-harbor", "harbor")):
        dump_json(
            cand.model_copy(update={"task_id": tid}),
            root / "artifacts" / "candidates" / tid / "candidate.json",
        )
        dump_json(
            ValidationReport(
                task_id=tid,
                passed=True,
                attempts=[
                    ValidationAttempt(
                        iteration=1,
                        lint_passed=True,
                        nop_reward=0.0,
                        oracle_reward=1.0,
                        passed=True,
                        runner=runner,
                    )
                ],
            ),
            root / "evidence" / tid / "validation.json",
        )
        dump_json(
            MutationReport(
                task_id=tid,
                results=[
                    MutantResult(
                        mutant_id=f"{tid}-m1",
                        operator="cmp_flip",
                        file="src/click/utils.py",
                        line=10,
                        original="a < b",
                        mutated="a >= b",
                        reward=0.0,
                        killed=True,
                        runner=runner,
                    )
                ],
                killed=3,
                evaluated=3,
                kill_rate=1.0,
                passed=True,
                runner=runner,
            ),
            root / "evidence" / tid / "mutation.json",
        )

    summary = rep_mod.export(root)
    assert summary["certified"] == ["demo-harbor"]
    assert len(summary["tasks"]) == 2
    assert (root / "evidence" / "EVIDENCE.md").exists()


# ------------------------------------------------------------------ integration (real Click, real pytest)
def _repo_py() -> Path:
    assert REPO is not None
    return prof_mod.ensure_venv(REPO, ROOT / "artifacts" / "venv")


def _candidate(tmp_path):
    prof = load_json(ProfileReport, ROOT / "artifacts" / "profile.json")
    spec = TaskSpec(
        task_id="demo-truncate",
        axis="termui_testing",
        title="truncate_text helper",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["a", "b", "c"],
        lint=LintResult(passed=True),
    )
    es = EditSet(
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
    arts = tmp_path / "artifacts"
    py = _repo_py()
    patch, f2p, p2p, gates, msgs = syn.evaluate_edit_set(spec, es, prof, REPO, arts, py)
    cand = Candidate(
        task_id=spec.task_id,
        spec=spec,
        edit_set=es,
        patch=patch,
        f2p=f2p,
        p2p=p2p,
        test_module="test_forge_demo_truncate",
        gates=gates,
        spec_audit=SpecAudit(passed=True, llm_ran=False),
        nop_failure_summaries=msgs,
    )
    return prof, cand, arts, py


@needs_repo
def test_pipeline_gates_pass_and_patch_is_clean(tmp_path):
    _, cand, _, _ = _candidate(tmp_path)
    assert all(g.passed for g in cand.gates)
    assert len(cand.f2p) == 5 and len(cand.p2p) > 2000
    assert cand.patch.startswith("diff --git a/src/click/utils.py b/src/click/utils.py")
    assert "tests/" not in cand.patch and "\r" not in cand.patch
    assert len(cand.nop_failure_summaries) == 5


@needs_repo
def test_gate_rejects_bad_solution(tmp_path):
    prof = load_json(ProfileReport, ROOT / "artifacts" / "profile.json")
    spec = TaskSpec(
        task_id="demo-bad",
        axis="termui_testing",
        title="t",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["a", "b", "c"],
        lint=LintResult(passed=True),
    )
    broken = EditOp(
        path="src/click/utils.py",
        op="search_replace",
        search="def make_str(value: t.Any) -> str:",
        replace='def truncate_text(text, width, *, placeholder="..."):\n    return text\n\n\ndef make_str(value: t.Any) -> str:',
    )
    es = EditSet(
        source_edits=[broken],
        test_content=TESTS,
        f2p=[
            "test_short_text_unchanged",
            "test_long_text_default_placeholder",
            "test_custom_and_empty_placeholder",
            "test_width_equal_to_placeholder",
            "test_width_too_small_raises",
        ],
    )
    with pytest.raises(syn.Rejected) as ei:
        syn.evaluate_edit_set(
            spec,
            es,
            prof,
            REPO,
            tmp_path / "a",
            _repo_py(),
        )
    assert any(g.name == "solution_f2p_pass" and not g.passed for g in ei.value.gates)


@needs_repo
def test_gate_rejects_test_that_passes_on_nop(tmp_path):
    prof = load_json(ProfileReport, ROOT / "artifacts" / "profile.json")
    spec = TaskSpec(
        task_id="demo-trivial",
        axis="termui_testing",
        title="t",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["a", "b", "c"],
        lint=LintResult(passed=True),
    )
    tests = TESTS + "\n\ndef test_always_true():\n    assert 1 == 1\n"
    es = EditSet(
        source_edits=[EDIT],
        test_content=tests,
        f2p=[
            "test_short_text_unchanged",
            "test_long_text_default_placeholder",
            "test_custom_and_empty_placeholder",
            "test_width_equal_to_placeholder",
            "test_width_too_small_raises",
            "test_always_true",
        ],
    )
    with pytest.raises(syn.Rejected) as ei:
        syn.evaluate_edit_set(
            spec,
            es,
            prof,
            REPO,
            tmp_path / "a",
            _repo_py(),
        )
    assert any(g.name == "nop_all_fail" and not g.passed for g in ei.value.gates)


@needs_repo
def test_mutation_gate_end_to_end(tmp_path):
    from factory.mutator import mutate

    prof, cand, arts, py = _candidate(tmp_path)
    rep = mutate(cand, prof, REPO, arts, tmp_path / "tasks", tmp_path / "evidence", py, n=3, runner="local")
    assert rep.evaluated == 3 and rep.passed and rep.kill_rate >= 2 / 3
    assert all(r.reward is not None and r.runner == "local" for r in rep.results)
