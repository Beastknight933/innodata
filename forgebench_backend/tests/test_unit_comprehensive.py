"""Comprehensive unit, validation, security, packaging, and failure-path tests for ForgeBench."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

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


# ------------------------------------------------------------------ schemas & helpers
def test_compute_reward_boundary_and_malformed_inputs():
    f2p = ["f1", "f2", "f3"]
    p2p = ["p1"]
    assert sch.compute_reward([], f2p, p2p) == 0.0  # type: ignore[arg-type]
    assert sch.compute_reward("corrupt", f2p, p2p) == 0.0  # type: ignore[arg-type]
    assert sch.compute_reward({"tests": "not-a-list"}, f2p, p2p) == 0.0
    assert sch.compute_reward({"tests": [None, "bad", {"nodeid": "f1", "outcome": "passed"}]}, f2p, []) == pytest.approx(1 / 3)
    assert sch.compute_reward({"tests": [{"nodeid": "p1", "outcome": "passed"}, {"nodeid": "f1", "outcome": "passed"}]}, [], p2p) == 0.0
    assert sch.compute_reward({"tests": [{"nodeid": "p1", "outcome": "skipped"}, {"nodeid": "f1", "outcome": "passed"}]}, ["f1"], p2p) == 0.0


def test_schema_validation_rejects_extra_fields_and_invalid_patterns():
    with pytest.raises(ValidationError):
        sch.PublicApi(
            module="notclick.utils",
            qualname="fn",
            change="add",
            signature="def fn()",
            summary="s",
        )
    with pytest.raises(ValidationError):
        sch.PublicApi(
            module="click.utils",
            qualname="123bad",
            change="add",
            signature="def fn()",
            summary="s",
        )
    with pytest.raises(ValidationError):
        sch.FeatureProposal(
            id="AB",
            axis="types",
            title="t",
            summary="s",
            behaviors=["1", "2"],
            public_api=API,
            target_files=["src/click/utils.py"],
            est_loc=20,
        )
    with pytest.raises(ValidationError):
        sch.LintResult(passed=True, violations=[], unexpected="extra")  # type: ignore[call-arg]


def test_task_module_name_and_write_lf_and_json_roundtrip(tmp_path):
    assert sch.task_module_name("Add-Foo_Bar.1") == "test_forge_add_foo_bar_1"
    f = tmp_path / "sub" / "sample.sh"
    sch.write_lf(f, "line1\r\nline2\rline3\n", executable=True)
    raw = f.read_bytes()
    assert b"\r" not in raw
    assert raw == b"line1\nline2\nline3\n"

    lr = sch.LintResult(passed=False, violations=["v1"])
    jp = tmp_path / "lint.json"
    sch.dump_json(lr, jp)
    loaded = sch.load_json(sch.LintResult, jp)
    assert loaded == lr
    assert '"a": 1' in sch.pretty({"b": 2, "a": 1})


def test_run_timeout_normalizes_crlf_and_returns_124():
    proc = sch.run(
        [sys.executable, "-c", "import sys, time; sys.stdout.write('hi\\n'); sys.stdout.flush(); time.sleep(5)"],
        timeout=0.4,
    )
    assert proc.returncode == 124
    assert "TIMEOUT after 0.4s" in proc.stderr
    assert "\r" not in proc.stdout and "\r" not in proc.stderr


# ------------------------------------------------------------------ llm & security
def test_resolve_model_precedence_whitespace_and_missing_key(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for k in ("FORGEBENCH_MODEL", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)

    with pytest.raises(llm_mod.LLMError, match="No LLM credentials"):
        llm_mod.resolve_model()

    monkeypatch.setenv("FORGEBENCH_MODEL", "   ")
    with pytest.raises(llm_mod.LLMError):
        llm_mod.resolve_model()

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key")
    assert llm_mod.resolve_model() == llm_mod.DEFAULT_MODELS["OPENROUTER_API_KEY"]

    monkeypatch.setenv("GEMINI_API_KEY", "gem-test-key")
    assert llm_mod.resolve_model() == llm_mod.DEFAULT_MODELS["GEMINI_API_KEY"]

    monkeypatch.setenv("FORGEBENCH_MODEL", "  custom/model-x  ")
    assert llm_mod.resolve_model() == "custom/model-x"


def test_resolve_model_reads_dotenv_without_overriding_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for k in ("FORGEBENCH_MODEL", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=from-dotenv\nFORGEBENCH_MODEL=gemini/from-dotenv\n", encoding="utf-8")
    assert llm_mod.resolve_model() == "gemini/from-dotenv"

    monkeypatch.setenv("FORGEBENCH_MODEL", "gemini/from-env")
    assert llm_mod.resolve_model() == "gemini/from-env"


def test_llm_non_transient_error_does_not_failover(tmp_path, monkeypatch):
    class AuthError(Exception):
        status_code = 401

    calls: list[str] = []

    def fake_completion(**kwargs):
        calls.append(kwargs["model"])
        raise AuthError("invalid api key secret-token-xyz")

    fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: False)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("GEMINI_API_KEY", "secret-token-xyz")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    llm_mod.set_log_dir(tmp_path / "ev")

    with pytest.raises(AuthError):
        llm_mod.complete_json("sys", "usr", sch.LintResult, stage="s", task_id="t")
    assert calls == ["gemini/gemini-3-flash-preview"]


def test_llm_transient_stream_disconnect_retries(tmp_path, monkeypatch):
    class APIError(Exception):
        status_code = None

    calls = {"n": 0}

    def fake_completion(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise APIError("peer closed connection without sending complete message body (incomplete chunked read)")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"passed": true, "violations": []}'))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        )

    fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: False)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    monkeypatch.setattr(llm_mod.time, "sleep", lambda _: None)
    llm_mod.set_log_dir(tmp_path / "ev")

    res = llm_mod.complete_json("sys", "usr", sch.LintResult, stage="s", task_id="t")
    assert res.passed is True and calls["n"] == 2


def test_llm_retries_validation_error_and_handles_empty_choices(tmp_path, monkeypatch):
    responses = [
        SimpleNamespace(choices=[], usage=None),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"passed": "bad_bool"}'))], usage=None),
        SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"passed": true, "violations": []}'))],
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=8),
        ),
    ]
    idx = {"i": 0}

    def fake_completion(**kwargs):
        r = responses[idx["i"]]
        idx["i"] += 1
        return r

    fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: True)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-never-log-me")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    llm_mod.set_log_dir(tmp_path / "ev")

    out = llm_mod.complete_json("sys", "usr", sch.LintResult, stage="spec", task_id="t2", max_attempts=3)
    assert out.passed is True
    calls_log = (tmp_path / "ev" / "llm_calls.jsonl").read_text(encoding="utf-8")
    assert calls_log.count("\n") == 3
    assert "sk-ant-never-log-me" not in calls_log
    for p in (tmp_path / "ev" / "llm_traces").glob("*.json"):
        assert "sk-ant-never-log-me" not in p.read_text(encoding="utf-8")


def test_llm_exhausts_validation_attempts_raises_llm_error(tmp_path, monkeypatch):
    def fake_completion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))], usage=None)

    fake_litellm = SimpleNamespace(completion=fake_completion, supports_response_schema=lambda model: False)
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("FORGEBENCH_MODEL", raising=False)
    llm_mod.set_log_dir(tmp_path / "ev")

    with pytest.raises(llm_mod.LLMError, match="no valid JSON after 2 attempts"):
        llm_mod.complete_json("sys", "usr", sch.LintResult, stage="plan", max_attempts=2)


# ------------------------------------------------------------------ stage 1 & 2 units
def test_profiler_symbol_map_and_read_outcomes(tmp_path):
    src = tmp_path / "src" / "click"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("from .core import Command as Command\n", encoding="utf-8")
    (src / "core.py").write_text(
        'MAX_ARGS = 10\n\nclass Command:\n    """A command."""\n    def run(self, x: int) -> str:\n        return str(x)\n'
        '    def _priv(self):\n        pass\n\ndef _helper():\n    pass\n',
        encoding="utf-8",
    )
    sym_map, exports = prof_mod.build_symbol_map(tmp_path)
    assert exports == ["Command"]
    assert "click.core" in sym_map
    by_q = {s.qualname: s for s in sym_map["click.core"]}
    assert by_q["MAX_ARGS"].kind == "constant" and by_q["MAX_ARGS"].public
    assert by_q["Command"].kind == "class" and by_q["Command"].public
    assert by_q["Command.run"].kind == "method" and by_q["Command.run"].public
    assert "x: int" in by_q["Command.run"].signature
    assert not by_q["Command._priv"].public
    assert not by_q["_helper"].public

    rep = tmp_path / "rep.json"
    rep.write_text(
        json.dumps({"tests": [{"nodeid": "a::t1", "outcome": "passed"}], "summary": {"passed": 1}}),
        encoding="utf-8",
    )
    outcomes, summary = prof_mod.read_outcomes(rep)
    assert outcomes == {"a::t1": "passed"} and summary == {"passed": 1}


def test_planner_novelty_gate_all_failure_modes(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "utils.py").write_text("def base_fn():\n    pass\n", encoding="utf-8")
    (repo / "CHANGES.md").write_text("Version 8.5.1\n- Added cool helper.\n", encoding="utf-8")
    sch.run(["git", "init", "-q"], cwd=repo, check=True)
    sch.run(["git", "config", "user.email", "t@e.com"], cwd=repo, check=True)
    sch.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    sch.run(["git", "add", "."], cwd=repo, check=True)
    sch.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    head = sch.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True).stdout.strip()

    prof = sch.ProfileReport.model_construct(
        symbol_map={
            "click.utils": [
                sch.SymbolInfo(qualname="base_fn", kind="function", module="click.utils", lineno=1, end_lineno=2)
            ]
        },
        exports=[],
    )
    bad_shape_prop = sch.FeatureProposal.model_construct(
        id="bad-prop",
        axis="types",
        title="Bad",
        summary="s",
        behaviors=["b1", "b2"],
        public_api=[
            sch.PublicApi(module="click.utils", qualname="missing_fn", change="modify", signature="def missing_fn()", summary="m"),
        ],
        target_files=["tests/test_x.py"],
        novelty_keywords=["cool helper"],
        est_loc=10,
    )
    v = plan_mod.novelty_gate(repo, prof, bad_shape_prop, None, False)
    checks = {c.name: c for c in v.checks}
    assert not v.passed
    assert not checks["symbol_collision"].passed
    assert not checks["upstream_main"].passed
    assert not checks["changelog"].passed
    assert not checks["shape"].passed

    # Also test post-pin upstream commit detection
    (repo / "src" / "click" / "utils.py").write_text("def base_fn():\n    pass\ndef future_fn():\n    pass\n", encoding="utf-8")
    sch.run(["git", "add", "."], cwd=repo, check=True)
    sch.run(["git", "commit", "-q", "-m", "add future_fn later"], cwd=repo, check=True)
    main_head = sch.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True).stdout.strip()
    sch.run(["git", "checkout", "-q", head], cwd=repo, check=True)

    future_prop = sch.FeatureProposal(
        id="future-prop",
        axis="types",
        title="Future",
        summary="s",
        behaviors=["b1", "b2", "b3"],
        public_api=[sch.PublicApi(module="click.utils", qualname="future_fn", change="add", signature="def future_fn()", summary="f")],
        target_files=["src/click/utils.py"],
        novelty_keywords=["future"],
        est_loc=10,
    )
    v2 = plan_mod.novelty_gate(repo, prof, future_prop, main_head, True)
    checks2 = {c.name: c for c in v2.checks}
    assert not checks2["git_history"].passed


# ------------------------------------------------------------------ stage 3 & 4 units
def test_specifier_length_crlf_dunder_and_coined_private_identifier():
    short = spec_mod.lint_instruction("too short truncate_text", API)
    assert not short.passed and any("outside" in v for v in short.violations)

    long_text = INSTRUCTION + ("x" * 7000)
    assert any("outside" in v for v in spec_mod.lint_instruction(long_text, API).violations)

    cr_text = INSTRUCTION.replace("\n", "\r\n")
    assert any("CR characters" in v for v in spec_mod.lint_instruction(cr_text, API).violations)

    dunder_ok = INSTRUCTION + "\nSupports `__repr__` cleanly.\n"
    assert spec_mod.lint_instruction(dunder_ok, API).passed

    patch = "+++ b/src/click/utils.py\n+def _secret_internal_calc(x):\n+    return x\n"
    echoed = INSTRUCTION + "\nAlso exposes `_secret_internal_calc`.\n"
    r = spec_mod.lint_instruction(echoed, API, known_names=set(), solution_patch=patch)
    assert any("solution-private identifier" in v for v in r.violations)

    # Regression: class stub with ellipsis methods in Interface block must pass,
    # while a class method with an implemented body must still fail.
    cls_api = [
        sch.PublicApi(
            module="click.types",
            qualname="MyParam",
            change="add",
            signature="class MyParam(ParamType):",
            summary="custom param",
        )
    ]
    cls_stub_md = (
        "Add `MyParam` to `click.types`.\n\n## Interface\n\n```python\n"
        "class MyParam(ParamType):\n"
        "    name: str\n"
        "    def convert(self, value: str, param, ctx) -> str: ...\n"
        "```\n\n"
        + ("Detailed observable behaviour rules and edge cases. " * 15)
    )
    assert spec_mod.lint_instruction(cls_stub_md, cls_api).passed
    cls_body_md = cls_stub_md.replace("...", "\n        return value")
    assert any("implemented body" in v for v in spec_mod.lint_instruction(cls_body_md, cls_api).violations)


def test_synthesizer_helpers_target_files_declared_params_and_audit():
    assert syn_mod.declared_params("def foo(self, a: int, /, b: str, *args, c: bool = True, **kw) -> None") == [
        "a",
        "b",
        "args",
        "c",
        "kw",
    ]
    assert syn_mod.declared_params("class MyType():") == []
    assert syn_mod.declared_params("class MyType(a, b=1):") == ["a", "b"]

    # Static spec audit checks non-0/1/2 exit codes and startswith/endswith
    test_src = (
        "def test_exit_and_prefix():\n"
        "    res = run()\n"
        "    assert res.exit_code == 42\n"
        '    assert res.output.startswith("Error: custom unstated prefix")\n'
    )
    findings = syn_mod.static_spec_audit(INSTRUCTION, test_src)
    assert any("exit code 42" in f for f in findings)
    assert any("custom unstated prefix" in f for f in findings)


def test_synthesizer_compile_changed_and_make_patch_rejects_cr(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "u.py").write_text("x = 1\n", encoding="utf-8")
    sch.run(["git", "init", "-q"], cwd=repo, check=True)
    sch.run(["git", "config", "user.email", "t@e.com"], cwd=repo, check=True)
    sch.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    sch.run(["git", "add", "."], cwd=repo, check=True)
    sch.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    (repo / "src" / "click" / "broken.py").write_text("def bad(:\n", encoding="utf-8")
    errs = syn_mod.compile_changed(repo)
    assert any("broken.py" in e for e in errs)

    # Regression: _read_target_files must accommodate full src/click/core.py (~149k chars) without truncating
    large_src = "x = 1\n" * 25_000  # 150,000 chars
    sch.write_lf(repo / "src" / "click" / "core.py", large_src)
    rendered = syn_mod._read_target_files(repo, ["src/click/core.py"])
    assert "truncated" not in rendered and len(rendered) > 149_000


# ------------------------------------------------------------------ stage 5, 6, 7 & reporter units
def test_packager_dockerfile_task_toml_and_crlf_guard(tmp_path):
    df = pkg_mod.dockerfile()
    assert sch.CLICK_SHA in df and sch.PYTHON_IMAGE in df and "pip install --no-cache-dir -e /app" in df

    spec = sch.TaskSpec(
        task_id="demo-task",
        axis="types",
        title="Demo",
        instruction_md=INSTRUCTION,
        public_api=API,
        behaviors=["b1", "b2", "b3"],
        lint=sch.LintResult(passed=True),
    )
    cand = sch.Candidate(
        task_id="demo-task",
        spec=spec,
        edit_set=sch.EditSet(source_edits=[EDIT], test_content=TESTS, f2p=["test_short_text_unchanged"]),
        patch="diff --git a/src/click/utils.py b/src/click/utils.py\n",
        f2p=["tests/test_forge_demo_task.py::test_short_text_unchanged"],
        p2p=["tests/test_basic.py::test_x"],
        test_module="test_forge_demo_task",
        gates=[],
        spec_audit=sch.SpecAudit(passed=True, llm_ran=False),
    )
    tdir = pkg_mod.build_task(cand, tmp_path / "tasks")
    assert (tdir / "task.toml").is_file()
    assert (tdir / "environment" / "Dockerfile").is_file()
    assert (tdir / "solution" / "solve.sh").is_file()
    assert (tdir / "tests" / "test.sh").is_file()
    assert (tdir / "tests" / "grade.py").is_file()

    # Subprocess execution of generated grade.py against real JSON files
    rep_file = tmp_path / "report.json"
    spec_file = tdir / "tests" / "spec.json"
    rep_file.write_text(
        json.dumps(
            {
                "tests": [
                    {"nodeid": "tests/test_basic.py::test_x", "outcome": "passed"},
                    {"nodeid": "tests/test_forge_demo_task.py::test_short_text_unchanged", "outcome": "passed"},
                ]
            }
        ),
        encoding="utf-8",
    )
    gproc = sch.run([sys.executable, str(tdir / "tests" / "grade.py"), str(rep_file), str(spec_file)], check=True)
    assert gproc.stdout.strip() == "1.0"

    # Missing report -> grade.py outputs 0.0 cleanly
    gproc2 = sch.run([sys.executable, str(tdir / "tests" / "grade.py"), str(tmp_path / "missing.json"), str(spec_file)], check=True)
    assert gproc2.stdout.strip() == "0.0"

    # CR detection
    (tdir / "bad.txt").write_bytes(b"hello\r\n")
    with pytest.raises(ValueError, match="CR character"):
        pkg_mod.assert_lf_only(tdir)


def test_validator_failure_paths_unavailable_harbor_docker_and_corrupt_reward(tmp_path, monkeypatch):
    monkeypatch.setattr(val_mod, "_harbor_bin", lambda: None)
    assert not val_mod.harbor_available()
    ok_harbor, findings_harbor = val_mod.lint_task(tmp_path, runner="harbor")
    assert not ok_harbor and "harbor CLI not found" in findings_harbor[0]

    ok_local_missing, findings_local = val_mod.lint_task(tmp_path, runner="local")
    assert not ok_local_missing and "missing required files" in findings_local[0]

    monkeypatch.setattr(val_mod, "docker_available", lambda: False)
    assert val_mod._resolve_runner("auto") == "local"

    # OSError when invoking harbor CLI falls back cleanly in local mode and fails in harbor mode
    monkeypatch.setattr(val_mod, "_harbor_bin", lambda: "blocked-harbor")
    monkeypatch.setattr(val_mod, "run", lambda *a, **kw: (_ for _ in ()).throw(OSError("blocked by policy")))
    ok_h2, f_h2 = val_mod.lint_task(tmp_path, runner="harbor")
    assert not ok_h2 and "failed to execute" in f_h2[0]
    ok_l2, f_l2 = val_mod.lint_task(tmp_path, runner="local")
    assert not ok_l2 and "missing required files" in f_l2[0]

    # Corrupt reward.txt in harbor_trial returns (None, diagnostic)
    job_dir = tmp_path / "jobs" / "j1" / "trial1" / "verifier"
    job_dir.mkdir(parents=True)
    (job_dir / "reward.txt").write_text("not-a-float\n", encoding="utf-8")
    monkeypatch.setattr(val_mod, "rmtree_force", lambda *a, **kw: None)
    monkeypatch.setattr(val_mod, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, "", ""))
    rew, dig = val_mod.harbor_trial(tmp_path, "oracle", tmp_path / "jobs", "j1")
    assert rew is None and "invalid reward.txt" in dig


def test_mutator_operators_and_apply_mutation_guards(tmp_path):
    src = (
        "def calc(a, b):\n"
        "    if a == 1 and not b:\n"
        "        return True\n"
        "    return a + 2\n"
    )
    muts = mut_mod.generate_mutations("src/click/m.py", src, {1, 2, 3, 4})
    ops = {m.operator for m in muts}
    assert {"cmp_flip", "bool_flip", "not_remove", "const_flip", "const_int", "arith_swap", "return_none", "if_negate"} <= ops

    (tmp_path / "src" / "click").mkdir(parents=True)
    target = tmp_path / "src" / "click" / "m.py"
    target.write_text(src, encoding="utf-8")
    assert mut_mod.apply_mutation(tmp_path, muts[0])

    # Mismatched original span fails safely
    bad_m = mut_mod.Mutation("cmp_flip", "src/click/m.py", 2, 0, 5, "WRONG", "RIGHT")
    assert not mut_mod.apply_mutation(tmp_path, bad_m)

    # Empty patch -> no added lines
    assert mut_mod.added_lines("") == {}
    assert mut_mod.added_lines("--- a/tests/t.py\n+++ b/tests/t.py\n@@ -1 +1 @@\n+x=1\n") == {}


def test_reporter_export_handles_empty_workspace_and_corrupt_jsonl(tmp_path):
    summary = rep_mod.export(tmp_path)
    assert summary["certified"] == []
    assert summary["tasks"] == []
    assert summary["profile"] is None and summary["plan"] is None
    assert (tmp_path / "evidence" / "summary.json").is_file()
    assert (tmp_path / "evidence" / "EVIDENCE.md").is_file()

    (tmp_path / "evidence" / "llm_calls.jsonl").write_text("{corrupt\n", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        rep_mod.export(tmp_path)


def test_cli_parser_accepts_all_subcommands_and_rejects_invalid():
    p = cli_mod.build_parser()
    for cmd in ("init-repo", "profile", "plan", "specify", "synthesize", "package", "validate", "mutate", "report", "run-all"):
        args = p.parse_args(["--root", "r", "--repo", "c", cmd])
        assert args.cmd == cmd
    assert p.parse_args(["validate", "--task", "t1", "--runner", "local"]).runner == "local"
    assert p.parse_args(["mutate", "--mutants", "5"]).mutants == 5
    with pytest.raises(SystemExit):
        p.parse_args(["nonexistent-command"])
