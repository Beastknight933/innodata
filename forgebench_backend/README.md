# ForgeBench Backend

Deterministic, self-verifying coding benchmark factory for `pallets/click` (`8.5.1`, commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) producing **Harbor 0.25** evaluation packages through seven Pydantic-typed stages.

## Setup

```bash
cd forgebench_backend
python -m venv .venv
# Linux / WSL2:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -e .
```

Configure an LLM provider via environment variables or a local `.env` file (never commit `.env` or keys):

```bash
export GEMINI_API_KEY="..."
export FORGEBENCH_MODEL="gemini/gemini-3-flash-preview"
export LITELLM_LOCAL_MODEL_COST_MAP=True
# Alternatives: ANTHROPIC_API_KEY (anthropic/claude-sonnet-5-5), OPENROUTER_API_KEY (openrouter/qwen/qwen3-coder:free)
```

> **Note:** Full Harbor container certification (`certified` in `evidence/summary.json`) requires Docker Engine + Harbor (recommended on WSL2 Ubuntu / Linux). Use `--runner local` on `validate` / `mutate` / `run-all` for offline debugging without Docker.

## Usage

```bash
# Clone and pin pallets/click at cf19179e8e2fd54c601378cec9e0d21bb12b6fb1
forgebench --repo click-base init-repo

# Run all 7 stages end-to-end
forgebench --repo click-base run-all
```

Individual stages (`profile`, `plan`, `specify`, `synthesize`, `package`, `validate`, `mutate`, `report`) also run independently and read/write typed JSON contracts under `artifacts/`, Harbor bundles under `tasks/`, and audit records under `evidence/`.

## Testing

```bash
pytest tests/
```

Runs 49 offline unit and regression tests without API keys or Docker. Set `FORGEBENCH_CLICK_REPO=<path-to-pinned-click>` with `artifacts/profile.json` present to enable the 4 real-Click integration tests (note: the committed `artifacts/profile.json` contains 2,434 Linux-passing `pass_to_pass` tests, so `solution_no_regression` integration checks require Linux/WSL2—on native Windows, Click skips 111 POSIX tests).
