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
- calls: 46 (failed/retried: 1), tokens in/out: 210300/107385, latency: 2967.8s

## Stage wall-clock (s)
- 2-plan: 119.81
- 3-specify: 1202.19
- 4-synthesize: 2174.54
