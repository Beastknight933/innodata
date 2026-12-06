"""Stage 6 - validate packaged tasks with Harbor and self-heal (<= 3 iterations).

Per iteration: ``harbor lint`` -> nop agent must score 0.0 -> oracle agent must score 1.0.
Failures feed a concise digest back into ``synthesizer.repair``, re-package, and retry.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tomllib
from pathlib import Path

from .packager import assert_lf_only, build_task
from .schemas import (
    Candidate,
    ProfileReport,
    ValidationAttempt,
    ValidationReport,
    compute_reward,
    dump_json,
    rmtree_force,
    run,
)
from .synthesizer import apply_patch, make_sandbox, repair, run_suite

LINT_IGNORE = ["shared-verifier"]


def docker_available() -> bool:
    try:
        return run(["docker", "info"], timeout=20).returncode == 0
    except OSError:
        return False


def _harbor_bin() -> str | None:
    found = shutil.which("harbor")
    if found:
        return found
    sibling = Path(sys.executable).parent / ("harbor.exe" if os.name == "nt" else "harbor")
    return str(sibling) if sibling.is_file() else None


def harbor_available() -> bool:
    return _harbor_bin() is not None


def resolve_runner(runner: str) -> str:
    if runner == "auto":
        return "harbor" if (docker_available() and harbor_available()) else "local"
    return runner


_resolve_runner = resolve_runner


def _local_lint_task(task_dir: Path) -> tuple[bool, list[str]]:
    """Structural check used in local mode when the harbor CLI is unavailable."""
    required = [
        "task.toml",
        "instruction.md",
        "environment/Dockerfile",
        "solution/solve.sh",
        "tests/test.sh",
        "tests/grade.py",
        "tests/spec.json",
    ]
    missing = [rel for rel in required if not (task_dir / rel).is_file()]
    if missing:
        return False, [f"missing required files: {', '.join(missing)}"]
    try:
        assert_lf_only(task_dir)
        toml_data = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
        spec_data = json.loads((task_dir / "tests" / "spec.json").read_text(encoding="utf-8"))
    except (ValueError, tomllib.TOMLDecodeError, json.JSONDecodeError) as exc:
        return False, [str(exc)]

    findings: list[str] = []
    try:
        from harbor.models.task.config import TaskConfig

        TaskConfig.model_validate(toml_data)
    except ImportError:
        pass
    except Exception as exc:
        findings.append(f"task.toml failed Harbor TaskConfig validation: {exc}")

    if not isinstance(spec_data, dict) or not isinstance(spec_data.get("fail_to_pass"), list):
        findings.append("tests/spec.json must be a JSON object with a fail_to_pass list")
    else:
        feature_files = list((task_dir / "tests").glob("test_forge_*.py"))
        if not feature_files:
            findings.append("missing feature test module (tests/test_forge_*.py)")
        for nodeid in spec_data.get("fail_to_pass", []):
            if isinstance(nodeid, str) and "::" in nodeid:
                rel_mod = nodeid.split("::", 1)[0]
                if not (task_dir / rel_mod).is_file():
                    findings.append(f"missing feature test module referenced by spec.json: {rel_mod}")
    return (not findings), findings


def lint_task(task_dir: Path, runner: str = "harbor") -> tuple[bool, list[str]]:
    harbor_bin = _harbor_bin()
    if not harbor_bin:
        if runner == "local":
            return _local_lint_task(task_dir)
        return False, ["harbor CLI not found on PATH"]
    cmd = [harbor_bin, "lint", "--json", str(task_dir)]
    for rule in LINT_IGNORE:
        cmd += ["--ignore", rule]
    try:
        p = run(cmd, timeout=120)
    except OSError as exc:
        if runner == "local":
            return _local_lint_task(task_dir)
        return False, [f"harbor lint failed to execute: {exc}"]
    findings: list[str] = []
    try:
        data = json.loads(p.stdout)
        for f in data if isinstance(data, list) else data.get("findings", []):
            findings.append(f"{f.get('rule', '?')}: {f.get('message', f)}")
    except json.JSONDecodeError:
        if p.returncode != 0:
            findings.append((p.stdout + p.stderr).strip()[-800:])
    return (p.returncode == 0 and not findings), findings


def _find_rewards(jobs_dir: Path) -> list[Path]:
    return sorted(jobs_dir.rglob("verifier/reward.txt"))


def harbor_trial(
    task_dir: Path,
    agent: str,
    jobs_root: Path,
    name: str,
    timeout: int = 3000,
) -> tuple[float | None, str]:
    """Run one Harbor trial and return ``(reward, digest_text)``."""
    jobs = jobs_root / name
    if jobs.exists():
        rmtree_force(jobs)
    harbor_bin = _harbor_bin() or "harbor"
    try:
        p = run(
            [
                harbor_bin,
                "run",
                "-p",
                str(task_dir),
                "-a",
                agent,
                "-e",
                "docker",
                "-o",
                str(jobs_root),
                "--job-name",
                name,
                "-y",
                "-q",
            ],
            timeout=timeout,
        )
    except OSError as exc:
        return None, f"harbor run failed to execute: {exc}"
    rewards = _find_rewards(jobs)
    digest = (p.stdout[-1500:] + "\n" + p.stderr[-1500:]) if not rewards else ""
    if not rewards:
        return None, digest
    raw_reward = rewards[0].read_text(encoding="utf-8").strip()
    try:
        reward = float(raw_reward)
    except ValueError as exc:
        return None, f"invalid reward.txt value (corrupted: {raw_reward!r}): {exc}\n{p.stdout[-1000:]}\n{p.stderr[-1000:]}"
    out = rewards[0].parent / "pytest-stdout.txt"
    if reward != (0.0 if agent == "nop" else 1.0) and out.exists():
        digest = out.read_text(encoding="utf-8", errors="replace")[-3000:]
    return reward, digest


def local_trial(
    cand: Candidate,
    agent: str,
    profile: ProfileReport,
    repo: Path,
    artifacts: Path,
    py: Path,
) -> tuple[float, str]:
    tree = make_sandbox(repo, artifacts / "sandbox" / f"{cand.task_id}-local-{agent}")
    try:
        if agent == "oracle":
            apply_patch(tree, cand.patch)
        report = run_suite(
            py,
            tree,
            cand.test_module,
            cand.edit_set.test_content,
            artifacts / "candidates" / cand.task_id / "runs" / f"local-{agent}.json",
        )
        reward = compute_reward(report, cand.f2p, cand.p2p)
        bad = [
            t["nodeid"]
            for t in report["tests"]
            if t["outcome"] != "passed" and t["nodeid"] in set(cand.f2p + cand.p2p)
        ]
        return reward, f"failing: {bad[:10]}" if (reward != (0.0 if agent == "nop" else 1.0)) else ""
    finally:
        rmtree_force(tree, ignore_errors=True)


def validate(
    cand: Candidate,
    profile: ProfileReport,
    repo: Path,
    artifacts: Path,
    tasks_dir: Path,
    evidence: Path,
    py: Path,
    max_iter: int = 3,
    runner: str = "auto",
) -> tuple[Candidate, ValidationReport]:
    resolved_runner = resolve_runner(runner)
    attempts: list[ValidationAttempt] = []
    jobs_root = evidence / "jobs" / cand.task_id
    try:
        for it in range(1, max_iter + 1):
            task_dir = build_task(cand, tasks_dir)
            lint_ok, findings = lint_task(task_dir, runner=resolved_runner)
            nop = oracle = None
            digest = ""
            if lint_ok:
                if resolved_runner == "harbor":
                    nop, d1 = harbor_trial(task_dir, "nop", jobs_root, f"{cand.task_id}-nop-{it}")
                    oracle, d2 = harbor_trial(task_dir, "oracle", jobs_root, f"{cand.task_id}-oracle-{it}")
                else:
                    nop, d1 = local_trial(cand, "nop", profile, repo, artifacts, py)
                    oracle, d2 = local_trial(cand, "oracle", profile, repo, artifacts, py)
                digest = "\n".join(x for x in (f"nop: {d1}" if d1 else "", f"oracle: {d2}" if d2 else "") if x)
            else:
                digest = "harbor lint findings:\n" + "\n".join(findings)
            ok = lint_ok and nop == 0.0 and oracle == 1.0
            att = ValidationAttempt(
                iteration=it,
                lint_passed=lint_ok,
                lint_findings=findings,
                nop_reward=nop,
                oracle_reward=oracle,
                passed=ok,
                runner=resolved_runner,
                failure_digest=digest[:4000],
            )
            attempts.append(att)
            if ok:
                break
            if it < max_iter:
                summary = f"nop_reward={nop} (want 0.0), oracle_reward={oracle} (want 1.0)\n{digest}"
                cand = repair(cand, summary, profile, repo, artifacts, py)
                att.repaired_with = f"synthesizer.repair -> attempt {cand.attempts}"
    finally:
        if attempts:
            report = ValidationReport(task_id=cand.task_id, passed=attempts[-1].passed, attempts=attempts)
            dump_json(report, evidence / cand.task_id / "validation.json")
    return cand, report
