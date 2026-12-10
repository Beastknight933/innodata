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

_AUTH_ERRORS = {
    "AuthenticationError",
    "PermissionDeniedError",
}

_MODEL_UNAVAILABLE_RE = re.compile(
    r"(?:model(?:s/[^\s'\"]+)?\s+(?:is\s+)?(?:not\s+found|does\s+not\s+exist|not\s+supported|unavailable|unknown|deprecated)"
    r"|unknown\s+model|invalid\s+model|model_not_found|unsupported\s+model)",
    re.I,
)

MAX_API_CALLS_PER_COMPLETION = 8
MAX_TOTAL_API_CALLS = 10

_LOG_DIR = Path(os.environ.get("FORGEBENCH_EVIDENCE_DIR", "evidence"))
_ROOT_DIR: Path | None = None


class LLMError(RuntimeError):
    pass


def set_log_dir(path: str | Path) -> None:
    global _LOG_DIR, _ROOT_DIR
    _LOG_DIR = Path(path)
    _ROOT_DIR = _LOG_DIR.parent


def _load_dotenv() -> None:
    try:
        from dotenv import find_dotenv, load_dotenv  # type: ignore[import-not-found]
    except ImportError:
        return
    if _ROOT_DIR is not None:
        root_env = _ROOT_DIR / ".env"
        if root_env.is_file():
            load_dotenv(dotenv_path=root_env, override=False)
    env_file = find_dotenv(usecwd=True)
    if env_file:
        load_dotenv(dotenv_path=env_file, override=False)


def _resolve_model_policy() -> tuple[str, bool]:
    """Return (selected_model, is_explicit_pin)."""
    _load_dotenv()
    model_override = os.environ.get("FORGEBENCH_MODEL", "").strip()
    if model_override:
        return model_override, True
    for key, model in DEFAULT_MODELS.items():
        if os.environ.get(key, "").strip():
            return model, False
    raise LLMError(
        "No LLM credentials: export GEMINI_API_KEY, ANTHROPIC_API_KEY, or OPENROUTER_API_KEY "
        "(or set FORGEBENCH_MODEL for a configured litellm provider)."
    )


def resolve_model() -> str:
    """FORGEBENCH_MODEL wins; otherwise pick by which provider key is set."""
    return _resolve_model_policy()[0]


def _sanitize_text(text: str) -> str:
    cleaned = text
    for env_key in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        secret = os.environ.get(env_key, "")
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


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


def _scan_json_object(source: str) -> dict | None:
    """Find the first valid JSON object inside text, ignoring non-JSON `{prose}` braces."""
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        pos = source.find("{", idx)
        if pos == -1:
            return None
        try:
            obj, _ = decoder.raw_decode(source, pos)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        idx = pos + 1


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
            scanned = _scan_json_object(source)
            if scanned is not None:
                return scanned
        for source in (unfenced, cleaned):
            start, end = source.find("{"), source.rfind("}")
            if start != -1 and end > start:
                candidate = source[start : end + 1]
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


def _classify_error(exc: Exception) -> str:
    """Classify provider exceptions into auth, model_unavailable, transient, or bad_request."""
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    msg = str(exc)
    if name in _AUTH_ERRORS or status in (401, 403):
        return "auth"
    if name == "NotFoundError" or status == 404:
        return "model_unavailable"
    if (name == "BadRequestError" or status == 400) and _MODEL_UNAVAILABLE_RE.search(msg):
        return "model_unavailable"
    if name in _TRANSIENT_ERRORS or status in (429, 500, 502, 503, 504):
        return "transient"
    if name == "APIError" and any(
        s in msg.lower() for s in ("peer closed connection", "incomplete chunked read", "temporarily", "overloaded")
    ):
        return "transient"
    return "bad_request"


def _is_transient(exc: Exception) -> bool:
    return _classify_error(exc) == "transient"


def _model_candidates(primary: str, *, allow_failover: bool = False) -> list[str]:
    if not allow_failover or not primary.startswith("gemini/"):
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
    fallback_retries: int = 2,
    base_delay: float = 1.0,
    allow_failover: bool = False,
    max_total_calls: int = MAX_API_CALLS_PER_COMPLETION,
):
    """Execute litellm.completion with bounded retries and explicit-policy Gemini failover."""
    candidates = _model_candidates(primary_model, allow_failover=allow_failover)
    last_exc: Exception | None = None
    attempts_used = 0
    fallback_reasons: list[str] = []

    for idx, candidate_model in enumerate(candidates):
        if attempts_used >= max_total_calls:
            break
        per_model_cap = retries_per_model if idx == 0 else fallback_retries
        retry = 0
        while retry < per_model_cap and attempts_used < max_total_calls:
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
            attempts_used += 1
            try:
                resp = litellm_mod.completion(**kwargs)
                meta = {
                    "selected_model": primary_model,
                    "attempt_count": attempts_used,
                    "fallback_reason": "; ".join(fallback_reasons),
                }
                return resp, candidate_model, meta
            except Exception as exc:
                kind = _classify_error(exc)
                last_exc = exc
                if kind in ("auth", "bad_request"):
                    raise
                reason = _sanitize_text(f"{candidate_model}: {type(exc).__name__}: {str(exc)[:180]}")
                if kind == "model_unavailable":
                    fallback_reasons.append(reason)
                    # Unavailable models cannot succeed on retry; immediately advance to next fallback.
                    break
                # Transient error: retry up to per_model_cap if budget remains, then fail over.
                retry += 1
                if retry < per_model_cap and attempts_used < max_total_calls:
                    time.sleep(base_delay * (2 ** (retry - 1)))
                else:
                    fallback_reasons.append(reason)
    if last_exc is not None:
        raise last_exc
    raise LLMError("API call budget exhausted before making completion request")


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
    max_api_calls: int = MAX_TOTAL_API_CALLS,
) -> T:
    """Request JSON validating against ``model_cls``, retrying validation errors with feedback."""
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm  # lazy import so offline tests and deterministic gates need no network/SDK

    litellm.drop_params = True

    primary_model, is_pinned = _resolve_model_policy()
    opt_in = os.environ.get("FORGEBENCH_GEMINI_FALLBACK", "").strip().lower()
    if is_pinned:
        allow_failover = opt_in in ("1", "true", "yes")
    else:
        allow_failover = opt_in not in ("0", "false", "no")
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
    total_api_calls = 0
    for attempt in range(1, max_attempts + 1):
        remaining_budget = max_api_calls - total_api_calls
        if remaining_budget <= 0:
            raise LLMError(f"{stage}: global API call budget ({max_api_calls}) exhausted: {last_err}")
        t0 = time.monotonic()
        try:
            resp, used_model, meta = _completion_with_failover(
                litellm,
                primary_model,
                messages,
                model_cls,
                temperature,
                max_tokens,
                allow_failover=allow_failover,
                max_total_calls=min(MAX_API_CALLS_PER_COMPLETION, remaining_budget),
            )
        except Exception as exc:
            _log_call(
                {
                    "stage": stage,
                    "task_id": task_id,
                    "selected_model": primary_model,
                    "model": primary_model,
                    "attempt": attempt,
                    "latency_s": round(time.monotonic() - t0, 3),
                    "ok": False,
                    "error": _sanitize_text(f"{type(exc).__name__}: {exc}")[:500],
                }
            )
            raise
        total_api_calls += meta["attempt_count"]
        latency = time.monotonic() - t0
        choices = getattr(resp, "choices", None) or []
        reply = (choices[0].message.content or "") if choices else ""
        usage = getattr(resp, "usage", None)
        record = {
            "stage": stage,
            "task_id": task_id,
            "selected_model": meta["selected_model"],
            "model": used_model,
            "fallback_reason": meta["fallback_reason"],
            "attempt": attempt,
            "attempt_count": meta["attempt_count"],
            "total_api_calls": total_api_calls,
            "latency_s": round(latency, 3),
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None),
        }
        try:
            obj = model_cls.model_validate(extract_json(reply))
            record["ok"] = True
            record["trace"] = _trace(stage, task_id, attempt, messages, _sanitize_text(reply))
            _log_call(record)
            return obj
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_err = str(exc)[:3000]
            record["ok"] = False
            record["error"] = _sanitize_text(last_err)[:500]
            record["trace"] = _trace(stage, task_id, attempt, messages, _sanitize_text(reply))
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
