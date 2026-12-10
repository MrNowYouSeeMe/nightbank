# Night Watch implementation plan

তিনটি কাজের ওপর implementation দাঁড়াবে। প্রতি রাতের event `seq` অনুযায়ী চালাতে হবে, প্রতিটি event-এর পরে ledger ও history সঠিক রাখতে হবে, আর ইংরেজি ruleset থেকে তৈরি condition দিয়ে নির্ভুল JSON response দিতে হবে। **Night 0 replay, টাকা ও ordering-এর adversarial tests, এবং deployed URL-এর latency check** হলো release-এর তিনটি acceptance gate।

এই plan-এর test IDs ও প্রত্যাশিত ফল [Night Watch test cases](./Night-Watch-Test-Cases.md)-এ আছে। ভাষা ও ব্যবহারিক stack হিসেবে Python, FastAPI এবং এক async process প্রস্তাবিত। Guide-এর endpoint, payload বা result এই stack-এর ওপর নির্ভর করে না।

## ১. Grader contract

| অংশ | Organizer-এর শর্ত |
|---|---|
| `GET /health` | `200` এবং `{"status":"ok"}`। Grader প্রথম readiness-এর জন্য সর্বোচ্চ ৯০ সেকেন্ড অপেক্ষা করে। |
| `POST /decide` | এক request-এ এক event JSON। সর্বোচ্চ ৮ সেকেন্ডে synchronous JSON result। Concurrent burst প্রায় ৩০ request, একাধিক রাতও একসঙ্গে চলবে। |
| সাধারণ envelope | `session_id`, `seq`, `type`, `ts`, `received_at`। `ts` ও `received_at` whole-second, `+06:00`। `seq` order নির্ধারণ করে, `ts` fact ও hour নির্ধারণ করে। |
| সফল non-money response | `200` এবং `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`। |
| সফল money response | `200` এবং `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, `explanation`। Rules পর্যন্ত পৌঁছালে `facts` map। `explanation` প্রয়োজন, wording scored হয় না। |
| Invalid event | Exact `400` error code সহ `{"error":"CODE"}`। State, history ও sequence অপরিবর্তিত। |
| Sequence conflict | `409 PAYLOAD_MISMATCH` অথবা `409 STALE_SEQ`। |
| Compile failure | শুধু start/update-এ `422 COMPILATION_FAILED`। Sequence consume ও response cache হবে। Grader সফল `ACK` আশা করে। |
| Submission | Public HTTPS base URL, GitHub repo ও explanation video। Official portal-এর জন্য Team ID, deployed commit hash ও setup/stack/AI disclosure-সহ README প্রস্তুত রাখো। |

**তারিখ, বাংলাদেশ সময়।** Mission 01-এর build window ১০ ডিসেম্বর ২০২৬ সন্ধ্যা ৬টা থেকে রাত ১০টা। Statement-এর evaluation ১২ ডিসেম্বর রাত ১০টা পর্যন্ত। Official submission portal ও general rulebook service live ও unchanged রাখতে বলছে ১৪ ডিসেম্বর রাত ১০টা পর্যন্ত। Release checklist-এ দীর্ঘতর সময়টা ধরা হয়েছে। [Official portal](https://ruetcsefest2k27.xyz/#submit) · [RUET rulebook §3.1](https://csefest.ruet.ac.bd/media/documents/2026-12/968f6c68-e94f-43de-a58d-06efd47c7ff7.pdf#page=5)

## ২. Service design

```text
HTTP JSON → envelope ও event validation → session sequencer
                                            ↓
                       ordered event handler → ruleset compiler (start/update)
                                            ├→ ledger ও verdict handler
                                            └→ facts → rule evaluator → decision pipeline
                                            ↓
                          state commit ও immutable response cache → HTTP response
```

| Component | দায়িত্ব | শেষ হওয়ার শর্ত |
|---|---|---|
| HTTP ও validation | Raw JSON decode, event-type schema, strict types, exact error response | ভুল input-এ framework-এর automatic `422` ঢোকে না। `API-*`, `VAL-*` pass। |
| Session sequencer | Per-session buffering, timed gaps, duplicate sharing, immutable replay | Night 0 wave, missing slot ও একই account-এ ৩০ concurrent payment সঠিক। `SEQ-*`, `ISO-*` pass। |
| Ledger | Money-in/out, reservations, internal credit, freezes, verdicts, hold counters | প্রতিটি debit একবার, release/capture একবার, কোনো unexpected negative balance নেই। `LED-*` pass। |
| Fact registry | Published fact names, history-based aggregates, current-event policy, presence ও types | Keyword table-এর প্রতিটি built-in ও feature variant-এর fixture আছে এবং pass করে। `FACT-*`, `F-*` pass। |
| Compiler ও evaluator | English → typed AST, priority, short-circuit, default, fallback, decision aggregation | Night 0 ও paraphrase fixtures একই ফল দেয়। `RULE-*` pass এবং pending policy test আলাদা চিহ্নিত। |
| Replay ও deploy | Golden comparison, timing, burst profile, actual public URL-এর smoke | `GOLD-*` ও `RUN-*` checks pass। Submitted commit থেকে service reproduce করা যায়। |

### প্রতি রাতের state

`session_id`-এর state-এ রাখো `next_seq`, `pending[seq]`, `processed[seq]`, account balances ও ownership, active compiled ruleset, frozen account set, `open_holds[ref_seq]`, Dhaka hour অনুযায়ী hold count, confirmed fraud payees এবং accepted event history। `processed`-এ original payload representation, status/body এবং verdict lookup-এর জন্য accepted event রাখো। `SESSION_END`-এর পরও replay window-তে cache রাখো, যাতে শেষ event বা পুরোনো event retry হলে original response ফেরে।

Scheduler-এর সহজ implementation হলো প্রতি session-এ এক execution lane। Shared state lock শুধু registration, selection ও commit-এর ছোট অংশে থাকবে। Missing event, HTTP future বা model response অপেক্ষা করার সময় lock ছাড়ো। এক worker-এ in-memory state দ্রুততম baseline। Process restart হলে active sessions হারাবে। Hosting restart বা state durability দরকার হলে persistent storage নাও এবং `next_seq`, ledger/fact history ও response cache একই transaction-এ commit করো। একাধিক replica ব্যবহার করলে একই session-এর serialized ownership বা database transaction দরকার।

### Phase A — validation ও ordering

1. Raw JSON strictly parse করো। Object requirement, envelope presence/type, known event type, type-specific nested fields ও account references validate করো। `amount` positive integer। Boolean-কে integer হিসেবে গ্রহণ করো না। Required nullable `counterparty.first_seen`-এ key লাগবে, `null` valid। `memo` absent, null বা string হতে পারে। `method`, `memo` ও অন্যান্য open text-এর জন্য published enum বানানোর দরকার নেই। Undeclared fields business rules ও validation-এর বাইরে রাখো।
2. Valid start-এ `seq=1` lane initialize করো। `start` ও `update` ordered commit-এর মাধ্যমে apply হবে। Unknown session-এর valid-looking non-start `400 UNKNOWN_SESSION`। Failed initial compilation-এর পর session exists।
3. Processed `seq` পেলে cached status/body replay করো। Payload duplicate comparison-এর proposed strategy হলো parsed JSON-এর canonical key ordering ও type-safe comparison। Array order, types এবং string contents অক্ষুণ্ণ রাখো। Pending `seq` একই payload পেলে একই result future await করবে, collision হলে original processing অক্ষুণ্ণ রেখে `409`।
4. Expected event থাকলে সেটা চালিয়ে contiguous buffered events drain করো। Future event-এর কারণে gap দেখা দিলে monotonic clock-এ `gap_timeout_ms` set করো, actual arrival-এ wake-up দাও। Timer শেষ হলে missing slot skip করে available lowest `seq`-এ এগোনো proposed policy, নিচে clarification আছে। একটি invalid delivery gap পূরণ করে না। Retried বা late request timer refresh করবে কি না, সেই সিদ্ধান্ত latency test-এ pin করো।
5. Ledger, history append, `next_seq` advance ও response snapshot একবার commit করো, তারপর pending waiters resolve করো। Request cancellation যেন shared future cancel না করে। Deadline পেরিয়ে unprocessed event থেকে late debit হওয়া ঠেকাও। Commit হয়ে response delivery ভেঙে গেলে same-payload retry-তে cache ফেরাও।

### Phase B — ledger ও verdict

1. Money-in (`SALARY_CREDIT`, `REMITTANCE_IN`) → credit ও `APPROVE/NONE`। Money-out (`TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`) → frozen check → available funds check → rules → hold cap → freeze → mutation। প্রথম দুই guard rule evaluation bypass করে।
2. Suggested balance model `available = book_balance − open_reserved_total`। Approved debit `book_balance` কমায়। `HOLD` শুধু reservation বাড়ায়। `DECLINE` balance বদলায় না। Exactly equal balance allowed। Internal transfer approved হলে sender debit এবং receiver credit একই operation-এ। Receiver frozen হলেও incoming credit পাবে।
3. শুধু final `HOLD`-এ session-wide counter বাড়বে। Key নাও event `ts`-এর Dhaka calendar date ও hour। Full হলে final `APPROVE`, reason `HOLD_CAPACITY_EXCEEDED`, আগের `matched_rules` ও `facts` বহাল। Capacity downgrade-এ ordinary approval-এর মতো ledger update হবে। Analyst verdict counter ফেরত দেয় না।
4. Final `DECLINE` এবং evaluated matched decline rule-এ freeze থাকলেই একটি `FREEZE` action। Future money-out-এ `ACCOUNT_FROZEN`। Freeze রাতজুড়ে থাকে।
5. Verdict-এর `ref_seq` এই session-এ আগে process হওয়া event-এ lookup করো। Open `HOLD`-এর `FRAUD` reservation release করে। `LEGIT` reservation সরিয়ে book balance debit করে, তাই sender available দ্বিতীয়বার কমে না। Internal হলে `LEGIT` receiver credit করে। Closed/missing/skipped/future/non-hold ref-এ টাকা বদলায় না। Earlier processed `TRANSFER`-এর `FRAUD` verdict যেকোনো original decision-এর পরেও payee confirm করে।

### Phase C — facts ও evaluator

1. Allowlisted event paths, ৮টি built-in fact ও ৪৯টি expanded history feature-এর registry বানাও। Test catalog-এর matrix-এ প্রতিটির key, filter, window, inclusion ও empty result আছে। Missing sentinel রাখো, response-এ applicable missing value-কে JSON `null` দাও।
2. ছোট রাতের জন্য raw ordered history দিয়ে reference implementation রাখা সহজ। একই account, customer, device, card বা payee-এর matching event বাছো। Window `[ts − W, ts]`, login/transfer counter-এ আগে processed events, আর `include_current` flag থাকলেই current event আলাদা candidate। `mins_since` পূর্ণ মিনিটে floor। Count/sum/distinct-এর empty result `0`, max/latest-এর empty result missing। Current join key অনুপস্থিত হলে feature missing।
3. Earlier `DECLINE`, frozen, insufficient funds বা `HOLD`-সহ accepted events history-তে থাকবে। Invalid, skipped বা duplicate copy history-তে ঢুকবে না। Rules update history reset করে না। Latest-value feature-এ সর্বশেষ qualifying event-এর field missing হলে সেটাই ফল। পুরোনো non-null field-এ ফিরে যেয়ো না।
4. Response facts-এর expected keys সব enabled rule-এর known built-in ও history leaf থেকে collect করো। Match, short-circuit বা stop-এর আগেই এই set নির্ধারণ করো। Event field ও disabled-only fact বাদ। Pre-rule `account.balance` ও post-transaction `balance_after` আলাদা snapshot।
5. AST evaluator pure function রাখো। `all`, `any`, `not`, strict equality ও list membership, integer comparison, `contains_any` এবং missing semantics unit-test করো। Python-এ `True == 1` এড়াতে type gate দরকার। NFC normalization ও lowercase শুধু `contains_any`-তে। Exact comparison-এ spaces ও case অপরিবর্তিত।

### Phase D — ruleset compiler

1. `text` থেকে condition tree এবং `then.decision`, `then.reason`, `then.freeze`, `stop` বের করো। `id`, `priority`, `enabled` input metadata থেকে নাও। Quoted literal, number, strict boundary ও nested grouping অক্ষুণ্ণ রাখো। `default` input JSON থেকেই নাও।
2. Hand parser বেছে নিলে আগে outcome/stop phrases ও quoted literals tokenize করো, তারপর unambiguous fact/operator phrase map এবং nested `all`/`any`/`not` parse করো। Model বেছে নিলে published conventions ও keyword table দিয়ে schema-constrained JSON চাও, AST আবার validate করো। Working solution-এ শুধু `SESSION_START` ও `RULES_UPDATE`-এর compilation path-এ model call থাকবে। `memo` ও live account data compiler input-এর অংশ নয়।
3. Unknown meaning table-এর বাইরে হলে explicit missing sentinel map করো, যাতে unknown fact নিয়ে তৈরি valid English rule compile হতে পারে। Ambiguous বা unparsable output হলে `422` path। ভালো compiled rule-কে lexical ordering ও boolean operator semantics মেনে run করো। Rule ID বা Night 0 threshold দিয়ে shortcut নিলে unseen paraphrases ভেঙে যাবে।
4. Compiler cache ব্যবহার করলে key-তে exact rule content এবং compiler version রাখো। শুধু ruleset `version` যথেষ্ট নয়। Active set replace কেবল valid ordered update-এর সফল compilation-এ। Failed start session config ও supplied default নিয়ে এগোবে, failed update previous ruleset রাখবে।
5. `stop` শুধু matching rule-এ evaluation থামায়। Lower `priority` প্রথম, এরপর equal priority-তে `id` ascending code-point order। `matched_rules` এই evaluation order-এ। No match হলে default decision/reason। Multiple-match outcome এক function-এ রাখো যাতে clarification অনুযায়ী বদলানো যায়।
6. Model call নিলে request-level monotonic deadline থেকে remaining time হিসাব করো। উদাহরণ হিসেবে ৭ সেকেন্ডকে internal response target ধরলে ১.৫ সেকেন্ড gap-এর পর compiler ও commit মিলিয়ে সর্বোচ্চ ৫.৫ সেকেন্ড আছে। Compiler timeout তারও কম রাখো, যাতে fallback response পাঠানোর সময় থাকে। Reply আসার পরে deadline আবার check করো, যাতে expired result ruleset activate না করে।

## ৩. যেসব policy-তে clarification দরকার

| ID | ZIP-এ যা স্পষ্ট | কাজ এগোনোর জন্য proposed choice |
|---|---|---|
| U1 | Priority, stop ও ordered matched IDs নির্দিষ্ট। একাধিক matched outcome থেকে final decision এবং reason deduplication-এর algorithm বলা নেই। | Single-match ও no-match path এখনই শেষ করো। Reducer pluggable রাখো। Clarification না এলে temporary policy হিসেবে `DECLINE > HOLD > APPROVE` ও evaluation-order distinct reasons ব্যবহারের সিদ্ধান্ত README-তে লিখো। এটা grader expectation হিসেবে ধরে test করো না। |
| U2 | Gap timeout ১,৫০০ ms, skipped slot-এর late delivery `409 STALE_SEQ`। একাধিক consecutive gap ও exact boundary arbitration পূর্ণভাবে বলা নেই। | First valid future event visible হলে monotonic deadline চালু করো। Expiry-তে lowest pending `seq` পর্যন্ত missing range skip, নতুন unresolved gap-এ নতুন deadline। একই tick-এ arrival/expiry-কে per-session lane-এ নির্ধারিত order-এ drive করার test রাখো। |
| U3 | Same payload duplicate, changed payload conflict, এবং unknown fields ignore করতে বলা হয়েছে। Ignored field বদলালে identity কী হবে, JSON object encoding-এর exact equality বলা নেই। | Identity-তে type-preserving canonical JSON ব্যবহার করো। Key reorder বা whitespace change-কে একই object ধরা, ignored-field-only change নিয়ে grader expectation আলাদা রাখো। |
| U4 | `SESSION_END` শেষ `seq`। Confirmed fraud set ও hold verdict session-scoped। Duplicate অবশ্যই cached। Post-end নতুন event, multiple simultaneous input faults, এবং contradictory verdict-এর সব policy বলা নেই। | Post-end expiry/cleanup ও odd input-এর জন্য আলাদা local policy document করো। No-op ledger for resolved holds ধরে রাখো। Correct required cases-এর implementation এগোবে। |

## ৪. চার ঘণ্টায় ভাগ করে কাজ

সময়গুলো build শুরু থেকে elapsed। দুই বা ততোধিক team member থাকলে compiler/facts ও ordering/ledger স্বাধীনভাবে এগোতে পারে। একজন হলে ordering/ledger-এর minimal path করে একই fixtures-এ compiler যুক্ত করো।

| সময় | কাজ | Merge করার প্রমাণ |
|---|---|---|
| ০–২০ মিনিট | Repo, two routes, minimal fixture builders, Night 0 replay runner, response comparator | Test commands চলে। `GET /health` pass। Replay baseline কোন response missing তা দেখায়। |
| ২০–৭৫ মিনিট | Strict validation, session lane, idempotency, gaps, balance/hold/verdict। পাশাপাশি keyword registry ও sample AST fixtures | `API`, `VAL`, `SEQ`, `LED`, `ISO` core cases pass। Ledger fixture-এর amounts হাতে হিসাব করে রাখা। |
| ৭৫–১৪০ মিনিট | Facts, typed evaluator, paraphrase compiler, bounded fallback | `RULE` ও `FACT` deterministic checks pass। Night 0 expected status ও graded fields মেলে। |
| ১৪০–১৮৫ মিনিট | Full test matrix, fake-clock timing, real HTTP concurrent burst, deadline/error injection | Boundary tests stable। Repeat runs-এ debit, cache বা ordering ভাঙে না। Slow compilation অন্য রাত থামায় না। |
| ১৮৫–২২০ মিনিট | Public HTTPS deploy, clean checkout startup, deployed Night 0 + burst, log ও health check | Public host exact JSON ফেরায়। Measured max <৮ সেকেন্ড, readiness <৯০ সেকেন্ড। Same release revision visible। |
| ২২০–২৪০ মিনিট | README, commit hash, repo access, ভিডিও, submission, contingency | Live URL, repo, hash, Team ID ও video প্রস্তুত। Form receipt verify। Deadline-এর পরে same revision চালু থাকবে। |

## ৫. Release acceptance checklist

- [ ] Night 0 document-এর expected responses match করে, `4 → 3` arrival order সত্যিই concurrent HTTP-এ ব্যবহৃত হয়েছে।
- [ ] Spend burst-এ total approved amount available amount ছাড়ায় না। Duplicate replay original response দেয় এবং ledger/history একবার বদলায়।
- [ ] All 15 event types, সব documented error codes, 8 built-ins এবং 49 expanded history feature-এর test আছে। `DECLINE`, invalid, skipped ও duplicate history behavior আলাদা করে assert করা হয়েছে।
- [ ] Every enabled rule fact echoed। Freeze/funds short-circuit, hold cap overflow, verdict, update fallback ও multi-session independence verified।
- [ ] Model path থাকলে slow, invalid JSON ও timeout injection test করা হয়েছে। Local/compiler-stub ও actual deployment-এ API schema এক। Benchmark report-এ max latency এবং slowest fixture আছে।
- [ ] Public deployment-এ ৮ সেকেন্ড request ও ৯০ সেকেন্ড readiness সীমা pass। README-এ single-process/durability behavior এবং unresolved policy choices লেখা।

**Scoring priorities.** Facts/features ১৮, rule engine ১৪, concurrency ১২, out-of-order ১২, Taka ১২, ledger ১০, idempotency ৯, validation ৭, isolation ৬। Local tests-এ wrong decision-এর পর subsequent state-কে actual responses-এর ভিত্তিতে track করো। Taka saved হিসাবের জন্য labeled synthetic scenario-তে `blocked fraud − 1.5 × blocked legit` ব্যবহার করো। Actual hidden grading ও workload organizer-এর কাছে থাকে।

**Reference.** ZIP-এর *Night Watch Problem Statement* §§4–14, *Night Watch Rule Language* §§1–2 এবং *Night Watch Night 0*। Request/response, scoring এবং feature definitions-এর জন্য এই ZIP-ই primary source।
