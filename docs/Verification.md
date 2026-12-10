# Nightbank verification report

Python 3.14.2, Windows, local HTTP through Uvicorn, one worker। Repo-এর supported local setup Python 3.11+। Public Render environment আলাদা acceptance target।

| Check | Evidence | Status |
|---|---|---|
| Python build and dependencies | All application sources parsed and imported by pytest/Uvicorn; `pip check` found no broken requirements | PASS |
| Types and lint | `mypy --check-untyped-defs` reported no issues in 9 source files; Ruff clean | PASS |
| API contract | `main.py`, `nightbank/contract.py`; actual HTTP `/health` and 12 malformed/non-object bodies | PASS |
| Official Night 0 | Actual HTTP replay with delivery `4 → 3`; 7 successful responses; maximum 0.032 s; original fixture hash matches ZIP | PASS |
| Ledger, ordering and isolation | 192/192 actual HTTP nights and 1,170 deliveries; 30-request rush maximum 0.110 s; seeded 150-step bank test against an independent book/reservation model | PASS |
| Facts and English compiler | 49 history keys and 8 built-ins through HTTP fixtures; 36 event-field wording cases and representative semantic contrasts through pytest | PASS on supplied cases |
| Deadline, cancellation, cache and compilation errors | 55 pytest cases total, including skipped debit, waiter cancellation, provider timeout isolation, `422` start/update fixtures, and mocked successful provider HTTP response | PASS |
| Combined line coverage | 907 of 978 measured application statements covered across pytest and Uvicorn replay | 93% |
| Security and diff | Credential-pattern scan, configured credential absent from checked files, no executable model output path, `git diff --check` clear | PASS |
| Live OpenAI fallback | Actual request received provider HTTP 401. Service returned documented `422 COMPILATION_FAILED` in 0.633 s | Provider authentication FAIL; successful live compile NOT VERIFIED |
| Public Render deploy | Blueprint and start/health config prepared | NOT VERIFIED |

Measured local HTTP latency for the 1,170 passing JSON deliveries: p50 **0.006 s**, p95 **0.029 s**, p99 **0.082 s**, max **1.512 s**. Local HTTP used the deterministic compiler and included the deliberate 1.5-second gap. Live model latency and hosted network latency require an authenticated provider and a deployed endpoint, respectively.

Fixture integrity separately covers 194 nights and 1,180 JSON deliveries, including the two injected compiler-fault nights. Those two nights run against the actual FastAPI routes in pytest using a fault-injection compiler. They are skipped by the ordinary black-box replay command because well-formed rules should compile during normal service operation.

The local reducer, duplicate identity and gap policies are documented in the [README](../README.md). Hidden grader behavior for unpublished cases, every possible English paraphrase and managed-host restart recovery remain outside the verified scope.
