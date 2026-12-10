# Nightbank

Night Watch-এর FastAPI service। প্রতি `session_id`-এর event `seq` অনুযায়ী process করে, available balance ও holds রাখে, English rules compile করে এবং official JSON format-এ decision দেয়। API routes `GET /health` ও `POST /decide`।

## Local setup

Python 3.11+ ব্যবহার করো। Repo root থেকে চালাও।

```powershell
python -m pip install -r requirements.txt
python -B -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

`GET /health` সফল হলে `200 {"status":"ok"}` আসবে। Standard wording-এর জন্য local compiler আছে। অপরিচিত wording-এর জন্য Responses API fallback চালাতে environment বা Render secret-এ `OPENAI_API_KEY` দাও। `OPENAI_MODEL`-এ Structured Outputs-supporting model override করা যায়। Offline test-এর জন্য `NIGHTBANK_OPENAI=0` ব্যবহার করা যায়। Provider rules-এর English text পায়। Payment decision, facts, balance এবং explanation local code থেকে আসে।

## Verification

```powershell
python -m pip install -r requirements-dev.txt
python -B -m pytest -q tests/test_service.py
python -B tests/verify_fixtures.py
python -B tests/run_http_suite.py
```

`run_http_suite.py` temporary loopback Uvicorn চালিয়ে official Night 0 এবং synthetic JSON nights actual service-এ replay করে। Provider fault tests `pytest`-এ controlled injection দিয়ে চালানো হয়। নিজের deployed URL পরীক্ষা করতে `python -B tests/replay.py https://YOUR-SERVICE.onrender.com` চালাও। [Test fixture instructions](tests/README.md)

[Reported Render findings and fixes](docs/qa/REPORTED_COMPILER_FINDINGS.md) · [System QA](docs/qa/TEST_REPORT.md) · [Initial implementation verification](docs/Verification.md)

## Render settings

Render Web Service-এ runtime Python, repo root, build `pip install -r requirements.txt`, start `uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1`, health path `/health`। `render.yaml`-এ একই configuration আছে। Instance count ও worker count ১ রাখো, কারণ sessions in memory থাকে। Restart, sleep বা redeploy হলে live state হারায়। Free Render instance idle হলে sleep করে। Public grading-এর আগে running service-এ Night 0 replay ও latency verify করো। [FastAPI on Render](https://render.com/docs/deploy-fastapi) · [Free instance behavior](https://render.com/docs/free)

## Implementation choices

- Mixed rule outcomes-এর local policy `DECLINE > HOLD > APPROVE`। Reasons first evaluation order-এ distinct রাখা হয়। Official handout conflicting matches-এর reducer নির্দিষ্ট করেনি। `nightbank.rules.reduce_outcome`-এ policy আছে।
- Duplicate identity পূর্ণ parsed JSON-এর sorted-key serialization। Business validation ও facts প্রতি event-type-এর published fields ব্যবহার করে। Ignored fields decision-কে প্রভাবিত করে না, তবে changed raw payload conflict হতে পারে। Duplicate object keys malformed।
- Gap timer monotonic। একই gap-এ future arrival timer reset করে না। Expiry হলে lowest pending `seq` পর্যন্ত missing range skip। Partial progress হলে নতুন gap-এর timer নতুন করে শুরু হয়।
- Uncommitted event-এর internal deadline পার হলে ledger-এ apply হয় না। Committed result-এর waiter disconnect হলেও immutable replay cache থাকে। `SESSION_END`-এর পরে cached duplicates পাওয়া যায়। Session state process lifetime পর্যন্ত থাকে।
- Earlier processed transfer-এর `FRAUD` verdict payee confirm করে। Closed hold-এর ledger আর বদলায় না। Conflicting analyst verdicts-এর জন্য grader আলাদা ordering rule প্রকাশ করেনি।

[Implementation plan](docs/Night-Watch-Implementation-Plan.md) · [OpenAI integration plan](docs/OpenAI-Integration-Plan.md) · [Test catalog](docs/Night-Watch-Test-Cases.md)
