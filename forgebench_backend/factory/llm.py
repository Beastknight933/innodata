"""LiteLLM wrapper: structured JSON in/out, json-repair, exponential backoff,
Gemini Flash failover, and token/latency logging.

Credentials are read exclusively from environment variables; secrets are never
written to disk, logs, or traces.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .schemas import write_lf

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODELS = {
    "ANTHROPIC_API_KEY": "anthropic/claude-sonnet-5-5",
    "GEMINI_API_KEY": "gemini/gemini-3-flash-preview",
    "OPENROUTER_API_KEY": "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
}

GEMINI_FALLBACK_MODELS = [
    "gemini/gemini-3.6-flash",
    "gemini/gemini-3.5-flash",
    "gemini/gemini-3.7-flash",
    "gemini/gemini-2.5-pro",
]

_TRANSIENT_ERRORS = {
    "ServiceUnavailableError",
    "RateLimitError",
    "APIConnectionError",
    "Timeout",
    "InternalServerError",
}

_LOG_DIR = Path(os.environ.get("FORGEBENCH_EVIDENCE_DIR", "evidence"))


class LLMError(RuntimeError):
    pass


def set_log_dir(path: str | Path) -> None:
    global _LOG_DIR
    _LOG_DIR = Path(path)


def _load_dotenv() -> None:
    try:
        from dotenv import find_dotenv, load_dotenv  # type: ignore[import-not-found]
    except ImportError:
        return
    env_file = find_dotenv(usecwd=True)
    if env_file:
        load_dotenv(dotenv_path=env_file, override=False)


def resolve_model() -> str:
    """FORGEBENCH_MODEL wins; otherwise pick by which provider key is set."""
    _load_dotenv()
    model_override = os.environ.get("FORGEBENCH_MODEL", "").strip()
    if model_override:
        return model_override
    for key, model in DEFAULT_MODELS.items():
        if os.environ.get(key, "").strip():
            return model
    raise LLMError(
        "No LLM credentials: export GEMINI_API_KEY, ANTHROPIC_API_KEY, or OPENROUTER_API_KEY "
        "(or set FORGEBENCH_MODEL for a configured litellm provider)."
    )


def _repair_json(text: str) -> object | None:
    try:
        import json_repair  # type: ignore[import-not-found]
    except ImportError:
        return None
    repaired = json_repair.loads(text)
    if isinstance(repaired, (dict, list)):
        return repaired
    return None


def _strip_outer_fence(text: str) -> str:
    """Strip an outer markdown code fence without truncating inner fences inside JSON strings."""
    if not text.startswith("```"):
        return text
    match = re.match(r"^```(?:[a-zA-Z0-9_-]+)?\s*\n?(.*)\n?```$", text, re.S)
    return match.group(1).strip() if match else text


def extract_json(text: str) -> object:
    """Parse JSON from a model reply, tolerating fences, prose, and minor syntax issues."""
    if not text or not text.strip():
        raise ValueError("empty model reply")
    cleaned = text.strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    unfenced = _strip_outer_fence(cleaned)
    if not unfenced:
        raise ValueError("empty JSON payload inside markdown fence")
    try:
        return json.loads(unfenced)
    except json.JSONDecodeError:
        for source in (unfenced, cleaned):
            start, end = source.find("{"), source.rfind("}")
            if start != -1 and end > start:
                candidate = source[start : end + 1]
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    repaired = _repair_json(candidate)
                    if repaired is not None:
                        return repaired
        repaired = _repair_json(unfenced)
        if repaired is not None:
            return repaired
        raise


def _log_call(record: dict) -> None:
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(_LOG_DIR / "llm_calls.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def _trace(stage: str, task_id: str | None, attempt: int, messages: list[dict], reply: str) -> str:
    digest = hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()[:12]
    name = f"{stage}-{task_id or 'global'}-{attempt}-{digest}.json"
    write_lf(
        _LOG_DIR / "llm_traces" / name,
        json.dumps({"messages": messages, "reply": reply}, indent=2) + "\n",
    )
    return name


def _is_transient(exc: Exception) -> bool:
    name = type(exc).__name__
    if name in _TRANSIENT_ERRORS:
        return True
    status = getattr(exc, "status_code", None)
    if status in (429, 500, 502, 503, 504):
        return True
    if name == "APIError":
        msg = str(exc).lower()
        if any(s in msg for s in ("peer closed connection", "incomplete chunked read", "temporarily", "overloaded")):
            return True
    return False


def _model_candidates(primary: str) -> list[str]:
    if not primary.startswith("gemini/"):
        return [primary]
    return [primary] + [m for m in GEMINI_FALLBACK_MODELS if m != primary]


def _completion_with_failover(
    litellm_mod,
    primary_model: str,
    messages: list[dict],
    model_cls: type[T],
    temperature: float,
    max_tokens: int,
    retries_per_model: int = 3,
    base_delay: float = 1.0,
):
    """Execute litellm.completion with exponential backoff and Gemini Flash failover."""
    last_exc: Exception | None = None
    for candidate_model in _model_candidates(primary_model):
        for retry in range(retries_per_model):
            kwargs: dict = {
                "model": candidate_model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            try:
                if litellm_mod.supports_response_schema(model=candidate_model):
                    kwargs["response_format"] = model_cls
            except Exception:
                pass
            try:
                return litellm_mod.completion(**kwargs), candidate_model
            except Exception as exc:
                if not _is_transient(exc):
                    raise
                last_exc = exc
                if retry + 1 < retries_per_model:
                    time.sleep(base_delay * (2**retry))
    assert last_exc is not None
    raise last_exc


def complete_json(
    system: str,
    user: str,
    model_cls: type[T],
    *,
    stage: str,
    task_id: str | None = None,
    max_attempts: int = 3,
    temperature: float = 0.0,
    max_tokens: int = 16000,
) -> T:
    """Request JSON validating against ``model_cls``, retrying validation errors with feedback."""
    primary_model = resolve_model()
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm  # lazy import so offline tests and deterministic gates need no network/SDK
    schema = json.dumps(model_cls.model_json_schema(), indent=1)
    sys_msg = (
        system.rstrip()
        + "\n\nReply with ONE JSON object only (no prose, no markdown fences) that validates against "
        + "this JSON Schema:\n"
        + schema
    )
    messages: list[dict] = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user},
    ]
    last_err = ""
    for attempt in range(1, max_attempts + 1):
        t0 = time.monotonic()
        resp, used_model = _completion_with_failover(
            litellm, primary_model, messages, model_cls, temperature, max_tokens
        )
        latency = time.monotonic() - t0
        choices = getattr(resp, "choices", None) or []
        reply = (choices[0].message.content or "") if choices else ""
        usage = getattr(resp, "usage", None)
        record = {
            "stage": stage,
            "task_id": task_id,
            "model": used_model,
            "attempt": attempt,
            "latency_s": round(latency, 3),
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None),
        }
        try:
            obj = model_cls.model_validate(extract_json(reply))
            record["ok"] = True
            record["trace"] = _trace(stage, task_id, attempt, messages, reply)
            _log_call(record)
            return obj
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_err = str(exc)[:3000]
            record["ok"] = False
            record["error"] = last_err[:500]
            record["trace"] = _trace(stage, task_id, attempt, messages, reply)
            _log_call(record)
            messages = messages + [
                {"role": "assistant", "content": reply},
                {
                    "role": "user",
                    "content": "Your reply was rejected:\n"
                    + last_err
                    + "\nReturn corrected JSON only, matching the schema exactly.",
                },
            ]
    raise LLMError(f"{stage}: no valid JSON after {max_attempts} attempts: {last_err}")
