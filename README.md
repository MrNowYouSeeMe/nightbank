# Nightbank

**A sequence-aware FastAPI service for Night Watch**

BYTE CITY AI Hackathon · RUET CSE Fest 2K27

Nightbank evaluates banking events against English fraud rules and returns decisions in the Night Watch JSON format. Each session has its own rules, event history, balances, holds, and replay cache. Published rule wording compiles locally, with an optional OpenAI fallback for unfamiliar wording.

[Quick start](#quick-start) · [Architecture](#architecture) · [API](#api) · [Testing](#testing) · [Render deployment](#render-deployment)

[Hosted health endpoint](https://nightbank.onrender.com/health) · [Official Night 0 fixture](tests/fixtures/official/Night_Watch_Night_0.json)

## Quick start

Use Python 3.11 or newer. From the repository root, run this in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:NIGHTBANK_OPENAI = "0"
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

<details>
<summary>macOS and Linux</summary>

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
NIGHTBANK_OPENAI=0 .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
```

</details>

In another terminal, check health and replay the official sample.

```powershell
curl.exe -fsS http://127.0.0.1:8000/health
python -B tests/replay.py http://127.0.0.1:8000 --only Night_Watch_Night_0
```

On macOS or Linux, use `curl` and `python3` for the same commands. Health returns `{"status":"ok"}`. The replay checks all seven deliveries, including the out-of-order wave and the transfer that returns `HOLD` with an available balance of `65000`.

### OpenAI fallback

| Environment variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | Authenticates Responses API calls for rules that need fallback. Set it in your process environment or as a Render secret. |
| `OPENAI_MODEL` | Selects a Responses API model with Structured Outputs support. The application default is `gpt-4o-mini`. |
| `NIGHTBANK_OPENAI` | Set to `0` for local-only compilation. With a configured key, use `1` or leave it unset to enable fallback. |

To load a local `.env` through Uvicorn, install [development requirements](requirements-dev.txt) and append `--env-file .env` to the start command. Clear the quick-start `NIGHTBANK_OPENAI=0` environment setting before enabling fallback. Keep `.env` local. The fallback receives English rule text. Transaction evaluation and ledger updates run in the service. [OpenAI integration notes](docs/OpenAI-Integration-Plan.md)

## Architecture

```mermaid
flowchart TD
    grader(["Grader · POST /decide"]) --> api["FastAPI · validate event"]
    api --> session["Session queue"]
    session -->|Cached duplicate| reply(["Return HTTP status and JSON"])
    session -->|Next event| route{"Event type"}

    route -->|Start or rules update| compiler["Compile English rules"]
    route -->|Money out| evaluate["Evaluate rules and facts"]
    route -->|Other events| state["Credit, verdict or history"]

    compiler -.->|Unfamiliar wording| provider["OpenAI Responses API"]
    provider -.->|Candidate rules| compiler

    compiler -->|Ruleset result| commit["Commit and cache"]
    evaluate -->|Decision| commit
    state --> commit
    commit --> reply

    classDef entry fill:#153451,stroke:#60A5FA,color:#F8FAFC,stroke-width:1.5px
    classDef local fill:#123B36,stroke:#2DD4BF,color:#F0FDFA,stroke-width:1.5px
    classDef optional fill:#37244C,stroke:#C084FC,color:#FAF5FF,stroke-width:1.5px
    class grader,api,reply entry
    class session,route,compiler,evaluate,state,commit local
    class provider optional
```

### Sequence gaps and retries

```mermaid
sequenceDiagram
    participant G as Grader
    participant S as Session worker

    G->>S: POST seq 3
    Note over G,S: Seq 2 is missing, so start the gap timer
    alt Seq 2 arrives in time
        G->>S: POST seq 2
        S-->>G: Resolve seq 2
        S-->>G: Resolve seq 3
    else Gap timer expires
        Note over G,S: Skip seq 2 and process seq 3
        S-->>G: Reply for seq 3
        G->>S: POST seq 2 late
        S-->>G: 409 STALE_SEQ
    end
    G->>S: Retry seq 3 with a new received_at
    S-->>G: Replay the original status and body
```

Pending retries share the original result. Duplicate identity ignores top-level `received_at` after validating it. A different payload at the same sequence returns `409 PAYLOAD_MISMATCH`.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Returns HTTP `200` and `{"status":"ok"}`. |
| `POST /decide` | Accepts one JSON event with `session_id`, `seq`, `type`, `ts`, `received_at`, and the fields required by its event type. |

Start a session with `SESSION_START` at sequence 1. Send money and history events, `RULES_UPDATE`, and analyst verdicts as needed. Close the session with `SESSION_END`. Accepted non-money events normally return `ACK`. Money events return `APPROVE`, `HOLD`, or `DECLINE` with the resulting available balance and explanation.

- **Rule decisions.** Evaluate rules in priority order and honor their stop flags. The winning decision follows `DECLINE > HOLD > APPROVE`. `matched_rules` lists every evaluated match. `reason_codes` lists distinct reasons from rules with the winning decision, in evaluation order.
- **Holds and settlement.** A hold reserves the amount. A `LEGIT` verdict captures an open hold and credits the recipient on an internal transfer. A `FRAUD` verdict releases an open hold and can confirm a transfer payee as fraudulent. The pipeline enforces available funds, account freezes, and hourly hold capacity.
- **Compilation failures.** A failed ruleset returns `422 COMPILATION_FAILED`. A failed start uses its configured default. A failed update leaves the previous ruleset active.
- **History.** Facts use accepted earlier events and the published time windows. A feature includes the current event where its definition calls for it. Dates and calendar-day facts use Dhaka time.

[Event schema and state transitions](docs/Night-Watch-Implementation-Plan.md) · [Test catalog](docs/Night-Watch-Test-Cases.md)

## Testing

From the repository root in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -B tests/verify_fixtures.py
.\.venv\Scripts\python.exe -B tests/run_http_suite.py --parallel 5
```

| Check | What it covers |
| --- | --- |
| `pytest -q` | Rule compilation, fact boundaries, balances, duplicate handling, concurrency, and regressions. |
| `tests/verify_fixtures.py` | Fixture shape, balances, feature expectations, and the official sample checksum. |
| `tests/run_http_suite.py` | Starts a temporary local Uvicorn server with OpenAI disabled and replays the official and synthetic fixtures over HTTP. |

To smoke-test the hosted service, replay Night 0 against its base URL.

```powershell
python -B tests/replay.py https://nightbank.onrender.com --only Night_Watch_Night_0 --skip-raw
```

[Fixture guide](tests/README.md) · [System QA](docs/qa/TEST_REPORT.md) · [Compiler fixes](docs/qa/REPORTED_COMPILER_FINDINGS.md) · [Implementation verification](docs/Verification.md)

## Render deployment

Use a **Python Web Service** connected to this repository. [Render FastAPI guide](https://render.com/docs/deploy-fastapi)

| Setting | Value |
| --- | --- |
| Branch | `main` |
| Root directory | Repository root |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1` |
| Health check path | `/health` |
| Instances | `1` |
| Optional environment | `OPENAI_API_KEY`, `OPENAI_MODEL`, `NIGHTBANK_OPENAI` |

The checked-in [Render Blueprint](render.yaml) has auto-deploy off. For a dashboard-managed service, check the service's Auto-Deploy setting. Use **Manual Deploy → Deploy latest commit** when deploying manually. [Render deploy settings](https://render.com/docs/deploys)

**Private repository access.** If clone fails with `could not read Username`, grant the Render GitHub app access to `MrNowYouSeeMe/nightbank` and select that Git credential on the service. The repository can remain private. [Render GitHub credential guide](https://render.com/docs/git-provider#fixing-github-app-permissions)

**One worker and one instance.** Sessions and replay responses live in process memory. Restart, idle spin-down, or redeploy resets that state. Finish active grader sessions before redeploying and use Night 0 to verify the new instance. [Render free instance behavior](https://render.com/docs/free)

## Repository map

| Path | Responsibility |
| --- | --- |
| [`main.py`](main.py) | FastAPI routes and application lifecycle |
| [`nightbank/contract.py`](nightbank/contract.py) | Input validation and duplicate fingerprints |
| [`nightbank/session.py`](nightbank/session.py) | Sequence gaps, deadlines, per-session workers, and replay |
| [`nightbank/english.py`](nightbank/english.py) and [`compiler.py`](nightbank/compiler.py) | Local parsing, rule compilation, and optional provider fallback |
| [`nightbank/rules.py`](nightbank/rules.py) and [`facts.py`](nightbank/facts.py) | Rule evaluation and the published fact registry |
| [`nightbank/ledger.py`](nightbank/ledger.py) | Balances, reservations, settlement, and freeze state |
| [`tests/`](tests/) and [`docs/`](docs/) | Regression suites, fixtures, and engineering notes |
