# Requirements traceability

| Requirement | Code | Evidence and scope |
|---|---|---|
| Public API shape and HTTP errors | `main.py`, `contract.py` | Existing replay, real Night 0, structured errors and the all-event field mutation matrix. Public access is blocked pending a service URL. |
| State, ordering, isolation and deadlines | `session.py` | Actual wave arrival recording, gap and stale fixture, parallel nights, 30 identical pending payments, expired start and debit, and slow compilation isolation. |
| Exact response replay | `session.py` | Full body equality across duplicates, original reply after balance and rule changes, ledger and history not applied twice. |
| English-to-AST semantics | `english.py`, `compiler.py`, `rules.py` | Numeric truth tables, 36 event-field mappings, nesting and spoken lists, missing-value behavior, semantic provider guards and live synthetic evaluations. |
| Known window and fact coverage | `facts.py`, `ledger.py` | 49 history feature keys and eight built-ins in verified fixture corpus, 49-fact load probes, inclusive calendar boundary, and schema-projection regressions. |
| Rule aggregation | `rules.py` | Six conflicting ordered pairs exercise the documented local reducer. Organizer confirmation remains absent. |
| Ledger, analyst settlements, hold quota and freeze | `ledger.py` | Existing per-feature and ledger fixtures with four independent mixed-event reference streams and explicit balance/reservation invariants. |
| Ruleset lifecycle and compiler recovery | `compiler.py`, `session.py` | Valid update, failed start/update, cached `422`, old rules preserved, new-rule activation in seq order, and benchmark/cache tests. |
| Local score | `tests/test_qa_reference.py` | Labeled synthetic positive-reference ratios, clipping and fraud-free handling. No organizer scores are inferred. |
| Production readiness and operation | `render.yaml`, `README.md` | Local readiness and latency measured. Public deployment, restart recovery, cold hosting load and live service revision remain unverified. |

Run `python -m pytest -q tests/test_service.py tests/test_adversarial_qa.py tests/test_qa_reference.py tests/test_qa_http.py` and `python tests/run_http_suite.py --parallel 5` for the executable local evidence. The fixture verifier and targeted tests are complementary. Passing one does not replace the other.
