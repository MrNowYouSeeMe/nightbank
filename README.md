# Nightbank

Night Watch-এর implementation plan, OpenAI integration plan ও official-format test suite।

- [OpenAI integration এবং explanation plan](docs/OpenAI-Integration-Plan.md)
- [Night Watch implementation plan](docs/Night-Watch-Implementation-Plan.md)
- [Test catalog](docs/Night-Watch-Test-Cases.md) ও [fixture চালানোর নির্দেশনা](tests/README.md)

`tests/fixtures/`-এর JSON-এ প্রতিটি request-এর প্রত্যাশিত output আছে। `check_replay.py` সেই স্থির output দিয়ে local stub তৈরি করে replay runner-এর HTTP behavior যাচাই করে। Competition API-এর behavior পরীক্ষা করতে `replay.py`-কে তোমার চালু service-এর base URL দিতে হবে।

```powershell
python -B tests/verify_fixtures.py
python -B tests/check_replay.py
python -B tests/replay.py http://127.0.0.1:8000 --only Night_Watch_Night_0
```

Fixture verification এবং local smoke test-এর জন্য Python 3.11+ যথেষ্ট। OpenAI integration implement করলে key server-side `OPENAI_API_KEY` environment variable বা deployment secret থেকে পড়বে।
