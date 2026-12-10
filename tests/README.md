# Night Watch official-format test fixtures

প্রতিটি night fixture-এ ZIP-এর Night 0-এর মতো `night`, `path`, `waves`, `saved_reference`, `saved_if_answered`, `night_taka` ও `deliveries` আছে। প্রতিটি delivery-তে `event`, `wave`, `status`, `body` এবং out-of-order wave হলে `block` আছে। Custom nights-এ নতুন account, rule wording, amounts, times ও history ব্যবহার করা হয়েছে।

| Folder | বিষয় |
|---|---|
| `fixtures/official` | ZIP থেকে byte-for-byte copied Night 0। |
| `fixtures/synthetic` | Hand-derived expectations সহ নতুন test nights। `feature-*-history` inclusive window, scoping ও aggregation exercise করে। `feature-*-empty` no-history বা current-only behavior পরীক্ষা করে। |
| `fixtures/fault` | Controlled compiler failure-এ documented `422` fallback ও replay পরীক্ষা। Local test configuration-এ compiler যেন `FAULT-START` এবং `FAULT-UPDATE` version-এ fail করে, সেটি configure করে চালাও। এই case-গুলোর rule text valid। |

Synthetic score metadata-এর জন্য সব unique accepted outgoing event-কে legitimate ধরে রাখা হয়েছে। Hidden grader-এর fraud labels পাওয়া যায়নি। `saved_reference` এবং `saved_if_answered` শুধু fixture metadata। Replay runner HTTP status ও response fields-এ assertions চালায়।

## Verify ও replay

Python 3.11+ ব্যবহার করো। কোনো package বা OpenAI key দরকার হয় না। PowerShell থেকে এই directory-তে চালাও।

```powershell
python -B .\verify_fixtures.py
python -B .\check_replay.py
```

`verify_fixtures.py` JSON shape, waves, first response replay, ledger changes, hold quota, verdict effect, published facts এবং official sample SHA-256 check করে। `check_replay.py` local HTTP stub দিয়ে runner-এর transport, concurrent wave, duplicate, stale slot, `422` ও malformed request path check করে। Stub fixture থেকে উত্তর দেয়। Actual decision ও English compilation পরীক্ষা করতে implementation-এর base URL ব্যবহার করো।

```powershell
python -B .\replay.py http://127.0.0.1:8000 --only Night_Watch_Night_0
python -B .\replay.py http://127.0.0.1:8000 --only isolation --parallel 2
python -B .\replay.py http://127.0.0.1:8000 --parallel 3
python -B .\replay.py http://127.0.0.1:8000 --fault-injection
```

Runner `waves[].order` অনুসরণ করে wave-এর request concurrent পাঠায়। Stale fixture-এ skip হওয়ার পরে late event পাঠাতে প্রায় ৪ সেকেন্ড বিরতি দেয়। Normal replay নতুন session IDs ব্যবহার করে, তাই একই running API-তে আবার চালানো যায়। Exact wire IDs চাইলে fresh service-এ `--literal-session-ids` দাও। `explanation`-এর text grader score করে না। Runner money event-এ nonempty explanation এবং duplicate-এ whole first response assert করে। Malformed/raw JSON-এর জন্য runner আলাদাভাবে ১২টি HTTP case পাঠায়। এর মধ্যে `NaN`, দুই ধরনের infinity, invalid UTF-8, trailing comma ও এক body-তে দুই JSON object আছে।

`audit-*` fixtures-এ overlapping holds, বিপরীত order-এ settlement, freeze-এর পর release/capture, balance বদলানোর পরও original decline replay, একই event-এ earlier-only ও current-inclusive sums, এবং পাঁচ ঘণ্টার history retention পরীক্ষা করা হয়।

Generated JSON আবার তৈরি করতে `python -B .\generate_fixtures.py`। Official Night 0 generator থেকে আলাদা থাকে।

## যেসব outcome organizer-এর clarification চায়

Judge clarification অনুযায়ী mixed matches-এর precedence `DECLINE > HOLD > APPROVE`। Winning decision-এর ruleগুলোর reasons evaluation order-এ একবার করে রাখা হয়। Pending ও processed duplicate-এ `received_at` বদলালেও একই response পাওয়া যায়। Fixtures-এ single gap, late arrival, timestamp-only retry এবং changed amount-এর conflict আছে। একসঙ্গে একাধিক gap skip ও repeated winning reason-এর exact grader oracle ZIP-এ নেই।

Primary references হল *Night Watch Problem Statement* §§5–8, 10 ও 14 এবং *Night Watch Rule Language* §§1–2।
