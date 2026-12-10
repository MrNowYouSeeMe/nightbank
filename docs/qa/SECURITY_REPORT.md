# Night Watch security QA

| Check | Observed result | Status |
|---|---|---|
| Runtime dependency advisory scan before upgrade | `pip-audit` reported five unique advisory IDs for Starlette 0.50.0. The tool printed each advisory twice. | FAIL, remediated |
| Runtime dependency advisory scan after upgrade | Pinned FastAPI 0.166.0 and Starlette 1.10.0. `pip-audit --requirement requirements.txt` reports no known vulnerabilities. `pip check` passed in the isolated project environment. | PASS |
| Strict HTTP input | Malformed JSON, non-object bodies, repeated keys, invalid UTF-8, non-finite literals, nested-field mutation and deeply nested malformed input exercised locally. | PASS on tested inputs |
| AI output handling | AST operators are allowlisted. Invalid tree shape, substituted windows and changed numeric boundaries can be rejected. Rule text and memo do not execute as code. | PASS on reviewed and tested paths |
| Credentials | `.env` is gitignored and untracked. Secret-pattern checks on tracked revisions and source files found no credential. The configured key was not printed. | PASS |
| External scope | Live compiler sent synthetic rule text to the configured OpenAI service. No organizer, other team or unknown deployment was probed. | PASS |

The dependency update addresses the installed package advisories. The audit does not establish exploitability of each original finding in Nightbank. Dev-only Starlette TestClient emits a deprecation warning for its HTTPX compatibility path. The independent loopback HTTP tests and production HTTP client use `httpx` directly. [FastAPI release notes](https://fastapi.tiangolo.com/release-notes/) · [Starlette releases](https://pypi.org/project/starlette/)
