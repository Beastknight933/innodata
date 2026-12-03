# CodeRelay — ForgeBench

Workspace for **ForgeBench**, a deterministic, self-verifying coding benchmark factory that transforms a pinned `pallets/click` (`8.5.1`, commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) repository into verified **Harbor 0.25** evaluation task packages.

## Repository Layout

- `forgebench_backend/` — Core 7-stage Python benchmark factory (`factory/`), test suite (`tests/`), pinned baseline profile (`artifacts/`), generated task packages (`tasks/`), and machine-checked audit trail (`evidence/`).

See [forgebench_backend/README.md](forgebench_backend/README.md) for setup, CLI commands, and architecture details.
