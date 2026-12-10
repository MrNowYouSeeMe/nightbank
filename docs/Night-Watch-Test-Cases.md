# Night Watch test cases

প্রথমে feature ও evaluator-এর deterministic unit tests চালাও, তারপর session ও ledger integration, শেষে বাস্তব HTTP replay। প্রতিটা case-এ **expected value fixture-এ লিখে রাখো**। Service-এর নিজের evaluator দিয়ে expected value তৈরি করলে একই ভুল দুই পাশেই থেকে যাবে। Implementation phases ও policy decisions-এর জন্য [implementation plan](./Night-Watch-Implementation-Plan.md) দেখো।

## Fixture ও assertion conventions

- প্রতিটা row fresh session, যেখানে row নিজে অন্য কথা বলেছে সেখানে একই session চালিয়ে যাও। Baseline-এ `A-1/C-1=100`, `A-2/C-2=50`, `hold_capacity_per_hour=1`, `gap_timeout_ms=1500`, ruleset default `APPROVE/NONE`, enabled rules শূন্য। Clock, amount, capacity বা ruleset উল্লেখ থাকলে baseline override করো।
- Default timestamps `2026-12-10T23:00:00+06:00` থেকে strictly increasing whole seconds। `received_at=ts` রাখা যায়, ordering test-এ উল্টো arrival বোঝাতে আলাদা valid value দাও। কোনো test-এ ``arrival order`` বদলালেও `ts` ও `seq`-এর relation ঠিক রাখো।
- Valid donor payload-এর জন্য Night 0-এর `SESSION_START`, `LOGIN`, `SIM_SWAP` ও `TRANSFER` structure ব্যবহার করা যায়। অন্য types-এর minimal builders নিচের schema table থেকে। Customer profile একই session-এ customer অনুযায়ী স্থির রাখো। Rule engine, ledger ও sequencer পরীক্ষায় fake compiler injection করা যায়, তারপর সেই একই HTTP path-এ actual English compiler দিয়ে golden replay চালাও।
- Error row-এ status ও exact `{"error":"CODE"}` assert করো। Successful rows-তে decision, array order, actions, balance ও facts assert করো। Money event-এর `explanation` meaningful nonempty string কি না দেখো। Expected response-এর key order দরকার নেই। Exact duplicate test-এ status ও সম্পূর্ণ stored body, explanation-সহ, প্রথম response-এর সঙ্গে মিলবে।
- Frozen/funds/credit bypass-এ `facts` absent বা `{}` দুটোই accepted। Rule engine-এ পৌঁছালে expected known fact-এর missing value `null`। ACK fixture-এর expected keys `decision`, `reason_codes`, `matched_rules`, `actions`।

## API ও validation

সব event-এ `session_id`, positive integer `seq`, `type`, `ts`, `received_at`। নিচের table-এর সব field required, চিহ্নিত optional/nullable ছাড়া। Successful smoke case-এ baseline default দিয়ে valid exemplar পাঠাও এবং সংশ্লিষ্ট row-এর shape assert করো।

| Event type | Envelope-এর অতিরিক্ত field | Baseline expect |
|---|---|---|
| `SESSION_START` | `config.night_start`, `night_end`, `hold_capacity_per_hour`, `gap_timeout_ms`, `accounts[]` (`account_id`, `customer_id`, `balance`), `rules` | ACK ও opening state |
| `SESSION_END` | কিছু নেই | ACK |
| `RULES_UPDATE` | পূর্ণ `rules` object | ACK ও updated ruleset |
| `LOGIN` | `customer`, `device_id`, `geo`, `success` | ACK |
| `SIM_SWAP` | `customer` | ACK |
| `DEVICE_CHANGE` | `customer`, `old_device_id`, `new_device_id` | ACK |
| `PASSWORD_RESET` | `customer`, `device_id`, `method` | ACK |
| `BENEFICIARY_ADD` | `customer`, `beneficiary` (`account_id`, `bank`, `name`) | ACK |
| `ANALYST_VERDICT` | `ref_seq`, `verdict` (`FRAUD`, `LEGIT`) | ACK |
| `SALARY_CREDIT` | `customer`, `account_id`, `amount`, `source` | `APPROVE`, credit |
| `REMITTANCE_IN` | `customer`, `account_id`, `amount`, `source_country` | `APPROVE`, credit |
| `TRANSFER` | `customer`, `account_id`, `amount`, `rail`, `device_id`, `geo`, `counterparty` (`account_id`, `bank`, `name`, required nullable `first_seen`), optional nullable `memo` | `APPROVE`, debit |
| `MFS_CASHOUT` | `customer`, `account_id`, `amount`, `agent_id`, `geo`, optional nullable `memo` | `APPROVE`, debit |
| `CARD_TXN` | `customer`, `account_id`, `amount`, `card_id`, `merchant` (`id`, `category`, `country`), `entry_mode` | `APPROVE`, debit |
| `BILL_PAY` | `customer`, `account_id`, `amount`, `biller_category` | `APPROVE`, debit |

`customer` fields `id`, `segment`, `age_band`, `account_age_days`, `last_active_days`, `avg_monthly_out`, `home_geo`। Published segments `STUDENT`, `SALARIED`, `BUSINESS`, `ELDERLY`, `EXPAT_FAMILY`, `GENERAL`। Age bands `18-25`, `26-35`, `36-45`, `46-59`, `60+`। Rails `NPSB`, `BEFTN`, `RTGS`, `INTERNAL`। Entry modes `ONLINE`, `POS`।

| ID | Setup ও action | Expected |
|---|---|---|
| API-01 | `GET /health` | `200 {"status":"ok"}` |
| API-02 | Table-এর ১৫টি valid type আলাদা fixture-এ পাঠাও। Two credits এবং four debits-এর `amount=1`। | Money `balance_after` baseline `100` থেকে credit `101` বা debit `99`। বাকি valid types ACK। |
| API-03 | Transfer-এর valid `memo` absent, `null`, `""` এবং Bangla/Banglish string আলাদাভাবে পাঠাও। `first_seen=null` বা valid date। `PASSWORD_RESET.method` arbitrary string। | সব request schema valid। Empty memo present string, null/absent missing fact। |
| API-04 | Valid `CARD_TXN`-এ an undeclared field `extra_debug` যোগ করো। Rule `txn.geo_is_home` পড়ে। | Extra field business logic-এ ignored। Card-এর `txn.geo_is_home` stays `null`। |
| VAL-01 | Broken JSON, empty body এবং valid non-object JSON (`[]`, `null`, `"x"`, `42`) আলাদা request। | প্রতিটা `400 MALFORMED_JSON`। |
| VAL-02 | Required envelope, required nested fields ও type-specific fields থেকে একবারে একটি key বাদ দাও। দ্বিতীয় parameter set-এ non-nullable required key `null` করো। | `400 MISSING_FIELD`। `first_seen=null` বিশেষভাবে valid, key absent `MISSING_FIELD`। |
| VAL-03 | Amount `0`, `-1`, `1.5`, `"10"`, `true` আলাদাভাবে। `seq=true`, `seq=0`, `success="false"`, `customer=[]` পৃথক events। | প্রত্যেকটি `400 INVALID_FIELD`। |
| VAL-04 | Impossible timestamp/date, malformed clock বা wrong timestamp format, unknown rail, entry mode, verdict, segment বা age band। প্রত্যেক request-এ একটি fault। | `400 INVALID_FIELD`। `avg_monthly_out=0` valid। |
| VAL-05 | Valid shape-এ unrecognized string event type, এবং আলাদা run-এ known type কিন্তু unknown session। | `400 UNKNOWN_TYPE` ও `400 UNKNOWN_SESSION` যথাক্রমে। |
| VAL-06 | Unknown sender account, এরপর valid sender সহ `INTERNAL` transfer to unknown recipient। Control হিসেবে external rail-এ valid `X-*` payee। | প্রথম দুটো `400 UNKNOWN_ACCOUNT`। External payee local account না হলেও valid। |
| VAL-07 | Invalid debit `seq=2` পাঠাও, একই `seq`-এ ঠিক করা debit 10, তারপর credit 1। | Error → `APPROVE` balance `90` → balance `91`। Invalid delivery cached বা counted হয়নি। |

## Ordering, replay ও isolation

নির্ভরযোগ্য scheduler tests-এ injected monotonic clock ব্যবহার করো। HTTP arrival test-এ separate concurrent requests, synchronization barrier এবং generous test harness deadline রাখো। `received_at`-এর বদলে observed arrival ও monotonically measured duration নথিভুক্ত করো।

| ID | Setup ও timeline | Expected |
|---|---|---|
| SEQ-01 | Expected `2`। `seq=3` debit 70 আগে পাঠাও, ৫০ ms পরে `seq=2` debit 40। | `3` প্রথমে pending। `2` balance `60`, `3` `DECLINE/INSUFFICIENT_FUNDS` balance `60`। |
| SEQ-02 | `3` debit 10 আসে, `2` absent। Fake clock `1499 ms`, তারপর `1500 ms`। `2` পাঠাও skip-এর অন্তত ৪ s পরে। | Deadline-এর আগে `3` pending। Gap ছাড়ার পরে `3` balance `90`। Late `2` `409 STALE_SEQ`, mutation শূন্য। |
| SEQ-03 | `3` debit 20 buffer করো। Invalid `2`, এরপর valid `2` debit 25 deadline-এর আগে। | `400` slot পূরণ করে না। Valid `2` balance `75`, `3` balance `55`। |
| SEQ-04 | `3` debit 10 ও তার exact duplicate দুটোই pending। এরপর `2` credit 5 এবং `4` credit 1। | `2=105`, দুইটা `3` response `95` ও identical, `4=96`। |
| SEQ-05 | Pending `3` debit 10-এর পরে `3` debit 20 পাঠাও, এরপর `2` credit 1। Finished `3`-এ আবার conflicting body পাঠাও। | দুটো mismatch `409 PAYLOAD_MISMATCH`। Accepted `3` balance `91`। |
| SEQ-06 | Start duplicate, `2` debit 20, `3` rules update to decline, `4` credit 5, পুরোনো `2` retry, `5` end এবং exact `5` retry। | Start ACK replay opening balance reset করে না। `2` retry original `80`, current available `85`। End ACK retransmission cached। |
| SEQ-07 | `4` transfer arrives before `3` rules update। `2` already processed। Update changes default to `DECLINE`। | `3` ACK, `4` applies replacement default। |
| SEQ-08 | ৩০ parallel debit, `seq=2..31`, opening `100`, each amount `10`। Supply mixed contiguous/out-of-order delivery সামান্য stagger-এ। | প্রথম ১০ logical debits approve, balances `90,80,…,0`। বাকি ২০ `DECLINE/INSUFFICIENT_FUNDS` balance `0`। সব response ৮ s-এর নিচে। |
| SEQ-09 | `2` open gap, `3`-এর HTTP waiter cancel, একই valid payload পুনরায় পাঠাও, `2` যথাসময়ে আসে। | Shared processing canceled হয় না। Returned accepted result বা replay এক debit-এর ফল। Local cancellation behavior, grader rule হিসেবে ধরে নিও না। |
| SEQ-10 | U2 probes। `5` pending, missing `2–4`। এরপর pending `7`, gap `6`। Fake clock-এ exact-boundary arrival ও timer-expiry আলাদা order-এ চালাও। | Selected timer policy deterministic। Skipped numbers never mutate state। Exact skip grouping ও tie ordering clarification-dependent। |
| SEQ-11 | U3 probes। Exact JSON object-কে whitespace/key order বদলে পাঠাও। এরপর শুধু ignored field বদলে পাঠাও। | Canonical parsed-object strategy-তে প্রথমটি replay। দ্বিতীয়টির জন্য local chosen identity policy assert, grader oracle unresolved। |
| SEQ-12 | Later `5` valid event buffered, then `4`, তারপর expected `2` ও `3`। চার request-ই আলাদা। | Once gap closes, responses reflect `2→3→4→5` even when handler futures complete in a different wall-clock order। |
| ISO-01 | দুই session-এ একই account/customer/card/payee IDs। S1 freeze ও fraud verdict, S2 baseline debit। উভয় session-এ একই seq ব্যবহার। | S2 debit succeeds, fraud fact false, balance independent। S1 state অপরিবর্তিত। |
| ISO-02 | S1 gap অপেক্ষায় অথবা injected slow compiler-এ। S2-তে valid credit এবং outgoing debit। | S2 responses S1 gap/compile শেষ হওয়ার আগেই আসে। Amounts ও response cache isolated। |

## Ledger ও decision pipeline

| ID | Setup ও actions | Expected |
|---|---|---|
| LED-01 | A1 salary 10, remittance 5, এরপর external transfer 15। | Balances `110 → 115 → 100`, credit reasons `NONE`, rules skipped, receiver local balance unchanged। |
| LED-02 | A1 debit 100, তারপর 1। | Exact balance `APPROVE → 0`। Next `DECLINE/INSUFFICIENT_FUNDS → 0`, facts absent/empty। |
| LED-03 | Matched freeze-decline rule-এ debit 10, পরের debit 101, credit 20, debit 1। | First `DECLINE` balance `100` ও এক `FREEZE(A-1)`। Second frozen reason funds-এর আগে, actions empty। Credit `120`। শেষ debit frozen। |
| LED-04 | Insufficient funds, তবে rule match করলে freeze হতো। পরের event amount within funds এবং conditional rule false। | First insufficient funds, no matches/facts/action। Second approve প্রমাণ করে freeze হয়নি। |
| LED-05 | Internal approve A1→A2 amount 30, এরপর A2 bill 80। | A1 available `70`, A2 `80` থেকে bill approve করে `0`। Internal replay credit আবার যোগ করে না। |
| LED-06 | Hold A1→A2 30; midway A2 credit 1; `LEGIT`; একই verdict আবার আলাদা seq-তে; A2 থেকে 81 debit। | A1 available hold-এর আগে `100`, পরে `70`, capture-এর পরও `70`। A2 `51 → 81`, duplicate effect নেই, debit `81` approved। Verdict ACK। |
| LED-07 | Hold A1→A2 30; `FRAUD`; আবার verdict; A1 amount 100 approve probe, A2 balance probe। | A1 `70 → 100`, আবার restore হয় না। A2 stays `50`। পরের transfer একই payee-কে করলে confirmed true। |
| LED-08 | Earlier `TRANSFER` original outcome `APPROVE` বা `DECLINE` দিয়ে independently test। তারপর fraud verdict। | মূল payment-এর টাকা ফেরত বা debit হয় না। Same payee fraud fact true, unrelated payee false। |
| LED-09 | Ref `LOGIN`, skipped seq, nonexistent/future event, এবং closed hold আলাদাভাবে verdict পাঠাও। | ACK। টাকা অপরিবর্তিত। Future event পরে hold হলে আগের verdict তাকে retroactively resolve করে না। |
| LED-10 | Hitting rule always `HOLD`, cap 1। A1 hold 20 at `23:05`; analyst `FRAUD`; A2 qualifying debit 10 same hour; A1 qualifies again `00:00` পরের দিন। | A1 `80 → 100`, A2 final `APPROVE/HOLD_CAPACITY_EXCEEDED → 40`, match/facts retained। Midnight A1 new hold 20 → `80`। |
| LED-11 | Cap 0 local fixture। Qualifying internal hold rule A1→A2 amount 20। | Overflow `APPROVE`, A1 `80` ও A2 `70`। Match/facts unchanged। Test assumes zero is valid config value। |
| LED-12 | Two concurrent requests qualifying for final hold with capacity 1, distinct accounts, same hour। | Lower `seq` final HOLD and uses one slot। Other approves with capacity reason। No double reservation quota। |
| LED-13 | Receiver A2 frozen by its own earlier decline, then A1 approved internal transfer 30 to A2। | Receiver is credited despite freeze, A1 `70`, A2 available `80`, A2 money-out remains frozen। |
| LED-14 | Approved debit with amount `3_000_000_000`, start balance `5_000_000_000`। | `APPROVE`, balance `2_000_000_000` retained exactly। |
| LED-15 | Parallel `seq=2`: A1→A2 internal `80`, `seq=3`: A2→A1 internal `100`। Deliver `3` before `2`। | `2` approve A1 `20`, A2 `130`। `3` approve A2 `30`, A1 `120`। Total remains `150`। |

## English compiler ও rule engine

Tests-এর দুই layer রাখো। Hand-authored AST দিয়ে boolean behavior isolate করো। এরপর equivalent English paraphrases compile করে expected AST semantics ও real decision/facts compare করো। `all` ও `any` children এর structural normalization করলে grouping ও leaf types assertion-এ ধরে রাখো।

| ID | Input বা mutation | Expected |
|---|---|---|
| RULE-01 | Rules empty, all disabled, বা enabled rules সব false। Defaults `APPROVE/NONE`, `HOLD/ACCOUNT_TAKEOVER`, `DECLINE/CARD_TESTING` আলাদা। | Correct configured default, no matches। Default hold capacity applies। Default decline no freeze action। |
| RULE-02 | তিনটি rules input shuffle করো। `id=A` ও `B` priority 10, `C` priority 20। সব match, একই outcome/reason, stop false। | `matched_rules=[A,B,C]`। Repeated reason list handling-এর exact oracle U1-এ pending। |
| RULE-03 | A stop=true কিন্তু condition false, B matches stop=true, C matches if visited। | শুধু B matches। C-only known fact থাকলে সেটি `facts`-এ থাকবে। |
| RULE-04 | A disabled হলে সেটি stop ও freeze করত। B enabled rule false, C enabled rule true। | A skipped, C matched, A-only facts absent। |
| RULE-05 | Price threshold 10-এ `gt/gte/lt/lte` প্রত্যেকটার জন্য 9, 10, 11। Negative constant ও >32-bit constant-এ boundary repeat। | `gt=F,F,T`, `gte=F,T,T`, `lt=T,F,F`, `lte=T,T,F`। Numeric boundaries exact। |
| RULE-06 | `eq/neq` exact strings `Cash` vs `cash`, `Cash `, mixed Bangla। Boolean `true` vs number `1`। `in/not_in` list-এ একই content ভিন্ন type সহ। | Exact string preserves case, spaces। Type mismatch for equality/inequality is false। Membership strict type। |
| RULE-07 | Missing field, explicit `null`, wrong-type fact, valid `0`, `false`, `""`। `is_missing`, `neq`, `not_in`, `not(leaf)` evaluate করো। | Missing/null only `is_missing=true`; non-missing operators false for missing/null। Negation flips child false। `0/false/""` present। |
| RULE-08 | Empty `all`, `any`, `in`, `not_in`, `contains_any`। Fact present এবং missing দুই সেট। | Empty all true, any false। Present simple fact in false, not_in true। contains_any empty false। Missing overrides not_in। |
| RULE-09 | `contains_any` on `CAFÉ` with decomposed `cafe\u0301`, mixed Bangla/English memo, non-string fact, and list with empty string। | NFC + lowercase matches first fixture। Bangla substring preserved। Non-string false। Empty substring matches any present string। |
| RULE-10 | Meaning `(A AND B AND (C OR D))`, ৫ levels পর্যন্ত nested `not` ও groups, quoted `"Cash AND Go"`, outcome first/last, apostrophe variation ও listed items। | Group boundaries preserved, literal text intact। Test vectors `(T,F,T,F)→F`, `(T,T,F,T)→T`, `(T,T,F,F)→F`। |
| RULE-11 | One known fact + undefined feature/window, rule reads unknown with `is_missing`। | Valid compiled rule। Unknown reads missing, `is_missing=true`। Unknown JSON fact key absent বা null। |
| RULE-12 | Successful replacement omits earlier ID, reuses version name in a separate test, introduces feature requiring earlier history। | Earlier ID gone, new text actually applied, no history reset। Compiler cache keyed by content। |
| RULE-13 | Inject compiler failure on `SESSION_START` with default `DECLINE`। Exact duplicate, then money-out seq=2। | First and duplicate `422 COMPILATION_FAILED` same body, session exists, seq 2 uses `DECLINE` supplied default, opening balance initialized once। |
| RULE-14 | Successful start, failing `RULES_UPDATE` seq=2, exact duplicate, seq=3 qualifying old rule। | Update and duplicate `422 COMPILATION_FAILED`, seq 3 uses old rules. Replaying a changed seq=2 payload yields mismatch। |
| RULE-15 | U1 probes। Mixed `APPROVE/HOLD/DECLINE` matches, repeated reasons and `NONE`, early stop before later freeze rule। | Assert `matched_rules` in evaluation order, stop behavior and no unvisited freeze. Final decision/reason policy assert separately after clarification। |
| RULE-16 | English outcome phrases for all five fraud-family reasons plus `NONE`, approvals, holds and declines, freeze/stop present or absent according to conventions। | Compiled enums exactly match published values। Final single-match outcome yields expected reason/action and does not guess risk from memo। |

## Built-in facts

| ID | Fact | Fixture ও expected |
|---|---|---|
| FACT-01 | `account.balance` | Opening `100`, previous hold `30`, current approved debit `10`। Fact `70` ও `balance_after=60`। |
| FACT-02 | `txn.hour` | `23:59:59+06:00` → `23`, `00:00:00+06:00` → `0`। `received_at` different hour হলেও same result। |
| FACT-03 | `txn.geo_is_home` | `geo="Dhaka"`, home `"Dhaka"` → true, `"dhaka"` → false। Card without geo → null। |
| FACT-04 | `txn.amount_pct_of_monthly_avg` | Amount 10, monthly average 3 → `333`; average 0 → `1000`। Use integer math without float। |
| FACT-05 | `counterparty.is_new` | Transfer required nullable `first_seen=null` → true, valid date → false, card → null। |
| FACT-06 | `counterparty.first_seen_days` | `first_seen=2026-12-10`, `ts=2026-12-11T00:00:01+06:00` → `1`; same date → `0`; null → null। |
| FACT-07 | `counterparty.confirmed_fraud` | Same payee before and after earlier processed transfer FRAUD verdict → false then true। Different session with same payee ID remains false। |
| FACT-08 | `counterparty.mins_since_beneficiary_add` | Same customer and same payee add twice। Latest add 119 s ago → `1`; another customer's latest add ignored; other payee/customer → null। |
| FACT-09 | Fact echo | Published facts referenced by matched/unmatched/stopped enabled rules appear exactly once, disabled-only facts absent, raw `event.*` absent। Known missing value present as `null`। |
| FACT-10 | History ownership | Before a rule update, process one `DECLINE` and one `HOLD` for the same account, replay the `HOLD`, and send one invalid attempt at a `seq` later skipped। After update, query `f.out_count_10m` with those events inside the window। Expected `2`। |

## History feature fixtures

প্রতিটা `F-*` row-এর example **fresh** history-তে চালাও। `T` current event-এর `ts`। `out` = transfer, MFS cash-out, card payment, bill payment। Unless specified past events relevant join key share করে, allowed type এবং filter satisfy করে। `null` মানে missing result।

**প্রতিটি window feature-এর parameterized edge tests।** Earlier timestamps `T−W−1s`, `T−W`, `T−1s`; exact boundary ও inside count হবে, just-outside বাদ। Add a wrong join key, wrong event type, wrong filter value, empty history, present current event ও key-missing current event। Include-current feature-এ current qualifying ও current not qualifying দুইটাই চালাও। Distinct aggregation-এ duplicate key এবং distinct key দাও। Latest/minutes tests-এ nearest qualifying event, newer wrong type বা wrong key, no history, এবং 59/60/119/120-second floor boundaries দাও।

| ID ও key | Scope এবং operation | Concrete fixture → expected |
|---|---|---|
| F-01 `f.agents_90m` | Account, MFS distinct `agent_id`, current included | Earlier agents G1,G1, current G2 → `2`; no prior, current qualifies → `1` |
| F-02 `f.bills_20m` | Account, bill count | Two bills and one transfer, current bill → `2` |
| F-03 `f.card_30m` | Card, card count 30m | Two same-card, one other-card → `2` |
| F-04 `f.card_cnt_5m` | Card, card count 5m | Past at 5m and 5m+1s → `1` |
| F-05 `f.card_count_10m` | Card, card count 10m | Past at 10m and 9m → `2` |
| F-06 `f.card_max_120m` | Card, amount max, current included | Prior `20,80`, current `100` → `100`; no earlier current qualifies → current amount |
| F-07 `f.card_max_30m` | Card, amount max, earlier only | Prior `20,80`, current `100` → `80`; empty → `null` |
| F-08 `f.card_txn_15m` | Card, card count 15m | Past at 15m, 12m and 16m → `2` |
| F-09 `f.cash_count_60m` | Customer, MFS count | Two same-customer plus one other customer → `2` |
| F-10 `f.cash_max_45m` | Account, MFS amount max | Prior `100,200`, current `300` → `200`; empty → `null` |
| F-11 `f.cashouts_10m` | Account, MFS count | Two cash-outs plus one bill → `2` |
| F-12 `f.cp_senders_30m` | Payee, transfer distinct sender accounts, current included | Earlier A1 twice and current A2 → `2`; other payee ignored |
| F-13 `f.cust_amt_60m` | Customer, transfer/login sum, skip absent amount | Earlier transfer `20`, login with no amount, bill `70` → `20` |
| F-14 `f.dev_big_60m` | Device, transfer/MFS count, `amount>=10000` | Prior `9999`, `10000`, `15000` → `2`; matching card ignored |
| F-15 `f.dev_fail_30m` | Device, failed login count | Two failures and one success on D1, one failure D2, current uses D1 → `2` |
| F-16 `f.dev_people_60m` | Device, distinct customer IDs of login/transfer | Customer C1 twice, C2 once, C3 only on current transfer → `2` |
| F-17 `f.devices_60m` | Customer, distinct login devices | D1,D1,D2, current transfer on D3 → `2` |
| F-18 `f.failed_25m` | Customer, failed logins | Fail at 25m and 25m+1s plus one success → `1` |
| F-19 `f.failed_logins_{N}m` | Customer, failed logins, N=20,30,45,60 | For each N place fail at N, fail just outside, success inside → `1` |
| F-20 `f.last_memo` | Account, latest transfer `memo` | Transfer memo `"old"`, latest transfer null, newest MFS memo `"other"` → `null` |
| F-21 `f.last_out_memo` | Account, latest transfer/MFS `memo` | Older transfer `"a"`, newer MFS `"খালি না"`, newest card → `"খালি না"` |
| F-22 `f.last_reset_method` | Customer, latest password reset `method` | Older `SMS_OTP`, newer `CALL_CENTER` → `"CALL_CENTER"` |
| F-23 `f.mins_since_device_change` | Customer, latest device change | Latest 119s ago → `1`; none → `null` |
| F-24 `f.mins_since_fail` | Customer, latest failed login | Fail 120s ago, newer successful login → `2` |
| F-25 `f.mins_since_login` | Customer, latest successful login | Success 179s ago, newer failure → `2` |
| F-26 `f.mins_since_out` | Account, latest out event | Bill 90s ago, newer salary credit → `1` |
| F-27 `f.mins_since_reset` | Customer, latest password reset | Reset 59s ago → `0`, none → `null` |
| F-28 `f.mins_since_sim_swap` | Customer, latest SIM swap | Same customer 359s ago, newer other customer → `5` |
| F-29 `f.new_device` | Customer, latest device change's `new_device_id` | Change D1→D2 then D2→D3; newer login D4 → `"D3"` |
| F-30 `f.out_cnt_60m` | Account, total earlier out events | One earlier each of 4 types + one remittance → `4` |
| F-31 `f.out_count_{N}m` | Account, total earlier out, N=10,15,20,25,30 | For each N one at lower boundary plus one inside and one just outside → `2` |
| F-32 `f.out_new_sum_90m` | Account, transfers with first_seen missing/null, sum | New payees amount `12,8`, known payee `30` → `20`। Use null for HTTP fixtures। Missing key branch only in isolated registry fixture। |
| F-33 `f.out_sum_30m_inc` | Account, out amount sum, current included | Earlier `10,20`, current `40` → `70` |
| F-34 `f.out_sum_{N}m` | Account, earlier out sum, N=15,30,60,90 | For each N past at boundary `10`, inside `20`, just outside `30`, current `40` → `30` |
| F-35 `f.payers_60m` | Payee, earlier transfer distinct senders | Earlier A1,A1,A2, current A3 → `2` |
| F-36 `f.senders_15m` | Payee, transfer distinct senders, current included | Earlier A1 at 15m, A2 just outside, current A3 → `2` |
| F-37 `f.senders_to_cp_60m` | Payee, transfer distinct senders, current included | Earlier A1 and A2, current A2 → `2`; current A3 variant → `3` |
| F-38 `f.small_card_10m` | Card, earlier card `amount<=100` count | Prior `1,100,101`, current `50` → `2` |
| F-39 `f.tr_max_60m` | Account, earlier transfer amount max | Earlier transfers `10,70`, MFS `90`, current transfer `100` → `70`; empty → `null` |

## Golden replay, load ও release

| ID | Run | Expected evidence |
|---|---|---|
| GOLD-01 | Read official `deliveries`, send `1,2`, then concurrent wave in `waves[].order=[4,3]`, then `5,6,7`। Compare each response by `seq`। | `1–5,7` `200 ACK`। `6` `200 HOLD`, reasons `[ACCOUNT_TAKEOVER]`, matches `[R-ATO-03]`, actions `[]`, balance `65000`। See exact facts below। |
| GOLD-02 | R-1/R-2 English independently compile, then exercise an equivalent rewording with same conditions and a one-value threshold mutation। | Wording alone preserves AST semantics and outcome। Threshold mutation flips the intended boundary only। |
| GOLD-03 | Test-only score fixture: fraud held 100, fraud declined 40, legit held 20, legit declined 10, additional approved transactions। | `Saved = 100 + 40 − 1.5 × (20 + 10) = 95`। Approved amounts do not contribute। |
| RUN-01 | Local real HTTP + deployed HTTPS. Warm Night 0, one missing wave, burst of 30 same-session requests, then mixed sessions with repeated account IDs। | Every response <8 s, exact JSON response, no 5xx, matches golden/wave/ledger oracles। Capture p50, p95 and max per route and host। |
| RUN-02 | Cold start health from outside hosting machine। Then fresh `SESSION_START` and valid money-out। | `/health` `200` within 90 s of first probe, subsequent start/decide <8 s। |
| RUN-03 | Force compiler invalid JSON, outage, slow completion just above application budget, duplicate update, parallel healthy session। | Bounded `422` with correct cached fallback, no late activation, unrelated session proceeds। Healthy compiler run tested independently through actual deployment configuration। |
| RUN-04 | If durable storage is chosen, restart service with a processed debit, an open hold and a cached `422` in one night। Retry debit and resolve hold after restart। | Stored state restored together, original debit reply replayed without second debit, hold resolved once and compile failure replayed। In-memory baseline documents state-loss behavior instead। |
| RUN-05 | Run overlapping nights A/B, same identifiers and rule version, randomized duplicate/out-of-order delivery with delays below gap timeout। Compare each against independently ordered reference messages। | Identical response per `seq` and no cross-night collisions across repeated seeded runs। Preserve seeds for any discovered failure। |
| RUN-06 | Deploy from pinned committed revision with README commands। Test public URL, repo access, deployed hash, video link and receipt। | Deployment serves submitted revision, tests repeat from clean checkout, form receipt confirms acceptance, service unchanged for published window। |

Night 0-এর `seq=6`-এর exact `facts` map:

```json
{
  "f.mins_since_sim_swap": 15,
  "counterparty.is_new": true,
  "f.out_count_10m": 0,
  "f.failed_logins_45m": 2
}
```

## Test চালানোর ক্রম

1. Pure registry/evaluator unit tests (`FACT`, `F`, `RULE-01..11`, `RULE-16`) এবং compiler semantic fixtures।
2. Same implementation path with local injected dependencies (`API`, `VAL`, `SEQ`, `ISO`, `LED`, `RULE-12..14`)। Test-only injection route add করার প্রয়োজন নেই।
3. Real HTTP `GOLD-01`, `GOLD-02`, `RUN-01..03`, `RUN-05`। Persistent configuration হলে `RUN-04`। U1–U4 policy probes tracked separately।
4. Discovered regression-এ minimal reproducer যোগ করো। আগে failing behavior reproduce, তারপর fix করে targeted test এবং relevant golden/replay suite rerun। Release run-এ maximum latency ও any unresolved assumption লিখে রাখো।

**Reference.** *Night Watch Problem Statement* §§5–8, 10–12 ও 14। *Night Watch Rule Language* §§1.3–1.8 এবং §2 keyword table। Night 0 JSON-এর `status`, `body` ও `waves.order` official golden input। বাকি numeric fixtures পরিকল্পনার জন্য তৈরি, যাতে expected হিসাব আলাদাভাবে যাচাই করা যায়।
