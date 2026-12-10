# Night Watch OpenAI integration plan

OpenAI-এর Responses API ব্যবহার করে `SESSION_START` ও `RULES_UPDATE`-এর ইংরেজি rules একবার structured condition-এ compile করো। প্রতিটি payment-এর সময় Nightbank-এর evaluator condition চালাবে, ledger update করবে এবং হিসাবের প্রমাণ থেকে explanation লিখবে। একই event পুনরায় এলে original response cache থেকে ফিরবে।

## কোন অংশে OpenAI থাকবে

| অংশ | Input ও output | Acceptance test |
|---|---|---|
| Rules compiler | Published keyword table, wording conventions ও incoming rules-এর `text` → strict JSON AST | Night 0-এর R-1/R-2 এবং নতুন wording-এর holdout cases-এ expected condition, threshold, action ও stop flag মেলে। |
| Rule explanation label | Rule text → optional ছোট human-readable condition label, rules compilation-এর সময় | Labels prediction বা decision-এর source নয়। Formatter only attaches a label for facts verified by the evaluator। |
| Decision explanation | Evaluator trace, reason codes, matched IDs, relevant facts ও finalized balance → এক বা দুই বাক্য | Numeric facts ও reason response-এর সঙ্গে exact match। Every payment path explanation পায়, compiler offline থাকলেও। |

### Compiler contract

1. Server-side Responses API client `OPENAI_API_KEY` থেকে credentials পড়ে। Local terminal environment ও hosting secret manager-এ key set করো। `.env` Git ignore-এ আছে। `OPENAI_MODEL` দিয়ে model select করা যায়। [OpenAI authentication](https://developers.openai.com/api/reference/overview/)
2. Responses API-তে Structured Outputs ও `strict: true` ব্যবহার করো। Instruction-এ official fact allowlist, exact operators, samples of nested grouping এবং interpretation rules দাও। Payload-এ rules-এর text পাঠাও। `id`, `priority`, `enabled`, ruleset default এবং ordering local code থেকেই নাও। Schema-তে decision/reason enum, freeze ও stop flags, এবং typed `predicate`, `all`, `any`, `not` nodes রাখো। Node type হিসেবে `not` প্রকাশ করা যায়। এর জন্য JSON Schema-এর unsupported `not` keyword লাগবে না। [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses)
3. AST shape pass করার পরেও local semantic validation লাগবে। Allowed operator/value types, numeric thresholds, quoted text, valid decision/freeze combinations ও max nesting যাচাই করো। Undefined fact official rules অনুযায়ী missing হিসেবে পড়বে। Rule-এর memo, transaction amount, account balance, customer identity ও verdict history compiler request-এর বাইরে থাকবে।
4. Same ruleset text ও compiler/prompt revision-এর hash দিয়ে successful result cache করো। Same `version` দিয়ে changed text এলে fresh compile। Active ruleset শুধু matching `seq` commit হলে বদলাবে। Compile budget হবে request deadline থেকে queue wait ও response margin বাদ দিয়ে অবশিষ্ট সময়। ৮ সেকেন্ডের contract-এ gap wait-ও ধরা হবে।
5. Structured Output refusal, incomplete output, schema mismatch, timeout বা provider error ঘটলে documented `422 COMPILATION_FAILED` policy প্রয়োগ করো। Failed update-এ previous ruleset থাকে। Failed start-এ opening state ও supplied default থাকে। Compiling বা retrying যেন অন্য session block না করে। [Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)

### English-to-AST semantic eval

Compiler-এর output schema pass করলেও একটি valid কিন্তু ভুল fact নির্বাচিত হতে পারে। Human-authored `text → expected AST` fixtures আলাদা রাখো। Generated money response থেকে expected AST বের করলে compiler ও evaluator-এর ভুল একে অন্যকে আড়াল করতে পারে। Keyword coverage target ৩৬ event field, ৮ built-in ও ৪৯ history variant। প্রতি keyword-এর তিনটি wording ধরলে ২৭৯ paraphrase fixture হয়। এটি local engineering target।

| Contrast pair | English-এ কোন পার্থক্য assert করবে |
|---|---|
| `f.out_sum_30m` / `f.out_sum_30m_inc` | Earlier-only বনাম current included। |
| `f.payers_60m` / `f.senders_to_cp_60m` | একই join key/window, current sender inclusion আলাদা। |
| `f.mins_since_login` / `f.mins_since_fail` | শেষ successful বনাম failed login। |
| `f.last_memo` / `f.last_out_memo` | Transfer বনাম transfer বা MFS cash-out। |
| `f.card_max_30m` / `f.card_max_120m` | Window ও inclusion দুটোই বদলায়। |

Independent checks-এ text-এর quoted literals NFC বা lowercase conversion ছাড়াই AST-তে মিলাও। Unambiguous phrases থেকে boundary, window, join scope, current inclusion, outcome, freeze ও stop independently cross-check করো। Nested groups ও extra/missing clauses-এর জন্য labeled AST এবং boundary truth vectors ব্যবহার করো। Cached AST immutable রাখো। Text-derived AST share করা যায়, আর `id`, priority ও enabled metadata প্রতিটি ruleset compile-এ আলাদাভাবে attach হবে। Cache ও parser policy বাছাইয়ের আগে provider run-এ semantic accuracy, confusion counts, cache hit/miss latency ও fallback দেখো।

## সুন্দর explanation-এর concrete format

Grader-এর `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after` ও `facts` official schema এবং actual engine result অনুযায়ী যাবে। Money event-এর `explanation` string-এ প্রথমে কী হয়েছে, তারপর relevant কারণ এবং দরকারে available balance বলো। মানুষের জন্য group separators ব্যবহার করা যায়, JSON integer field আগের numeric format-এ থাকবে।

Night 0-এর `seq=6`-এর explanation এভাবে লেখা যায়।

> Held ৳15,000 for review under R-ATO-03. Two logins failed in the last 45 minutes and the SIM was swapped 15 minutes ago. Available balance after the hold is ৳65,000.

এখানে ৳১৫,০০০, failed logins `2`, SIM swap `15` minutes, matched rule এবং ৳৬৫,০০০ engine trace থেকে আসবে। Fixed অংশ শুধু বাক্যের structure। Funds decline-এ required amount ও available balance বলো। Frozen account-এ freeze reason বলো। Hold capacity শেষ হলে approval ও override reason বলো। Model-assisted style দরকার হলে build time-এ approved phrase variants generate করে review করা যায়। Runtime-এ formatter verified values বসাবে এবং cache first response ধরে রাখবে।

## Implementation ও verification order

1. Compiler adapter-এর HTTP boundary fake provider দিয়ে পরীক্ষা করো। Responses schema, AST validation, invalid output, refusal, timeout, cache hit, changed-text cache miss, এবং old rule preservation cover করো।
2. Environment-এ configured paid key দিয়ে ছোট compiler-only eval চালাও। একটি Structured Outputs-capable fast model-কে base candidate ধরো। Holdout paraphrases, `and`/`or` grouping, strict number/bool types, quoted Bangla, unsupported facts এবং exact thresholds দিয়ে compare করো। Model বাছাই করো semantic accuracy, p95 compile latency ও cost দেখে।
3. Pure condition evaluator এবং ledger-এর সঙ্গে adapter জোড়া দাও। Test fixture-এর expected answers কেবল assertions ও stub-এর data। Runtime নিজের answer state ও compiled rules থেকে তৈরি করবে।
4. Format evaluator trace into explanations। `APPROVE`, `HOLD`, `DECLINE`, insufficient funds, account frozen, hold capacity ও credit sample manually check করো। Facts বা amounts fabricate হলে fail। Model unavailable থাকলেও money event path-এ explanation একইভাবে তৈরি হবে।
5. Real local endpoint-এ `tests/replay.py` চালাও। এরপর authorized deployment URL-এ official Night 0, new ruleset fixtures, parallel nights এবং ৩০-request burst চালাও। Target হলো official response fields exact, duplicates byte-equivalent JSON semantics, এবং worst `/decide` < ৮ সেকেন্ড।

**Delivery status.** Local compiler, OpenAI fallback adapter ও deterministic explanation formatter service-এ আছে। `pytest`-এ provider contract ও failure handling পরীক্ষা হয়। Live provider result ও deployment status [verification report](Verification.md)-এ আছে।
