# Compiler evaluation

`python -m tests.qa_live_compiler` reads the local ignored `.env` and sends synthetic rule text only to the configured Responses API model. Independently authored expected fact keys, outcomes and truth vectors are checked after AST validation.

| Case | Path | Evidence |
|---|---|---|
| Immediately spendable balance of at least 75 | Live provider | `account.balance`, inclusive comparison and three boundary vectors. PASS in 1.799 s. |
| Same-account outgoing sum with current event included | Live provider | `f.out_sum_30m_inc`, two vectors that differ from earlier-only sum. PASS in 2.770 s. |
| Quoted mixed-language memo, nested rail and amount predicates, freeze and stop | Live provider | Exact memo, three distinct fact keys, four truth vectors, exact outcome. PASS in 2.331 s. |
| Unsupported 17-minute failed-login feature | Deterministic local compiler and FastAPI regression | Unknown fact sentinel and two missing-value vectors. PASS. Actual HTTP `SESSION_START` ACK and matching `HOLD` verified in pytest. |

During diagnosis the raw provider failed the 17-minute forced-provider probe in three four-case runs. An isolated probe later returned the correct unknown sentinel. The failures remain evidence of semantic variability. Known unsupported windows now resolve locally, and independently recognizable predicates, explicit window substitutions and single numeric boundaries have guards in the provider adapter. The final representative run passed 3/3 **live provider** cases and 1/1 **local** case. That sample cannot estimate hidden-test semantic accuracy or general provider failure rates.

Local compiler tests cover the official keyword inventory through fixture replay and 36 explicit event-field mappings. Selected de Morgan/missing-value, nested and spoken grouping, confusable features, threshold equality and quote-preserving vectors run independently. Three live paraphrases for every one of the 93 published keys were NOT RUN. Successful compilation also remains bounded by each request deadline.
