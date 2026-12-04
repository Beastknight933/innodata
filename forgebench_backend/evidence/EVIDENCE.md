# ForgeBench evidence

Base: pallets/click `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (8.5.1).

## Stage 1 - profile
- 3x pytest determinism: **identical**, 2434 deterministic passing tests, 0 flaky excluded
- HEAD == pinned SHA: True; tag 8.5.1 peels to SHA: True

## Stage 2 - plan
- 10 proposals, 9 passed the novelty gate (origin/main @ `08b803cf32ceb2ae6a772c62d5da42757a897d44`), selected: regex-param-type, option-depends-on, command-help-epilog, group-default-callback, cli-runner-capture-prompts

## Tasks

| task | axis | f2p | p2p | nop | oracle | repairs | mutants killed | runner (val/mut) |
|---|---|---|---|---|---|---|---|---|

Harbor-certified (docker nop=0.0, oracle=1.0, kill-rate >= 2/3): **0**

## LLM usage
- calls: 32 (failed/retried: 0), tokens in/out: 42944/48367, latency: 1353.9s

## Stage wall-clock (s)
- 2-plan: 119.81
- 3-specify: 983.97
- 4-synthesize: 323.38
