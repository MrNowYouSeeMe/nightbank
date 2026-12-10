# Night Watch system QA report

**Decision: LOCALLY VERIFIED. Public Render verification is BLOCKED because no deployment URL was available.** These results cover the submitted fixtures, independent synthetic tests and actual local HTTP. Organizer hidden cases and unresolved policies remain outside the verified scope.

| Stage | Result |
|---|---|
| Initial baseline at `ceb03bc` | 55 pytest cases, 194 fixture nights and 192 real HTTP nights passed. The original fixture hash matched the provided ZIP. |
| First adversarial run | 64 of 69 targeted cases passed. Five new boundary or compiler cases failed. Separate provider guard tests reproduced two more validation gaps. |
| Final upgraded runtime | 146 pytest cases passed. Local random differential checks used four fixed seeds and 640 events plus duplicates. All three isolated mutants were detected. |
| Final HTTP regression | 192/192 nights, 1,170 deliveries and 12 malformed requests passed. Fixture verifier checked 194 nights and 1,180 deliveries. Two compiler-fault nights run separately through the real app with injected compiler failures. |
| Night 0 and modified Night 0 | Both real arrival traces were `1, 2, 4, 3, 5, 6, 7`. Official seq 6 matched its supplied `HOLD` and balance 65000. The independently recalculated midnight/ID/threshold variant declined at the new inclusive boundary and froze the renamed account. |
| Live compiler | Three paid-provider semantic cases passed, plus one deterministic unsupported-window regression. After the dependency upgrade, an actual `/decide` start compiled via OpenAI in 2.692 s and a later transfer applied the expected decision and fact. Earlier forced-provider failures are retained in the compiler report. |
| Build and static checks | Ruff, mypy, `pip check`, credential scan and Git whitespace check passed. Re-audit of runtime dependencies reported no known vulnerabilities. |

The 15-event matrix removes or changes declared fields one at a time and retries the same sequence successfully. Additional checks cover exact malformed-response shapes, numeric and clock boundaries, strict operator truth tables, published versus nonexistent feature windows, known facts in one response, incomplete starts, repeated and pending duplicates, hold quota, cross-session isolation, synthetic Taka Saved, ten-thousand-event history and real network timing.

## Commands

```powershell
python -m pytest -q -s tests/test_service.py tests/test_adversarial_qa.py tests/test_qa_reference.py tests/test_qa_http.py
python tests/verify_fixtures.py
python tests/run_http_suite.py --parallel 5
python -m tests.qa_live_compiler
python tests/qa_mutations.py
python -m ruff check main.py nightbank tests --no-cache
python -m mypy --check-untyped-defs main.py nightbank
python -m pip check
python -m pip_audit --requirement requirements.txt
```

## Evidence by area

- [Root causes and regression tests](BUG_REPORT.md)
- [Requirement-to-code mapping](REQUIREMENTS_TRACEABILITY.md)
- [Live compiler tests](COMPILER_EVALUATION.md)
- [Local benchmark measurements](PERFORMANCE_REPORT.md)
- [Dependency and input security](SECURITY_REPORT.md)
- [Unconfirmed implementation policies](ASSUMPTIONS.md)
- [Deployment validation](DEPLOYMENT_VALIDATION.md)

The 49 history keys and eight built-ins were checked in the supplied corpus and targeted probes. The full Cartesian product of every fact, event history and concurrency schedule was NOT RUN. Persistent restart recovery, exhaustive live English paraphrases and hosted resource usage were NOT RUN. These results establish no hidden grader score.
