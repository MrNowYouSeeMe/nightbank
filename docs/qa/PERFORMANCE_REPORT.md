# Night Watch local performance

Windows, Python 3.14.2, FastAPI 0.166.0 and Starlette 1.10.0. Each workload used loopback HTTP against one local Uvicorn worker in the isolated project environment. The local compiler was selected for repeatable load measurements.

| Workload | Passed | Failed / timeout | Min | Mean | p50 | p95 | p99 | Max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Official and synthetic regression | 1,170 | 0 / 0 | Not collected | Not collected | 0.003 s | 0.028 s | 0.093 s | 1.541 s |
| Rush of 10, 20 and 30 requests, three fixed seeds | 189 | 0 / 0 | 3.32 ms | 116.78 ms | 111.51 ms | 201.75 ms | 216.03 ms | 221.60 ms |
| Two, five and ten isolated concurrent sessions | 34 | 0 / 0 | 7.54 ms | 35.76 ms | 28.69 ms | 95.18 ms | 103.69 ms | 103.69 ms |
| 10,000 sequential history events and probes | 10,005 | 0 / 0 | 2.34 ms | 3.27 ms | 2.97 ms | 4.89 ms | 7.90 ms | 88.03 ms |

The ordinary fixture replay includes the deliberate 1.5-second gap. Local cold readiness was 0.541 s. Official Night 0 peaked at 0.027 s and its 30-payment rush fixture peaked at 0.122 s. The actual service received seq 4 before seq 3 using concurrent HTTP requests.

The 49-fact probes took 4.24 ms at 100 history rows, 12.45 ms at 1,000, 42.06 ms at 5,000 and 51.96 ms at 10,000. The combined seeded rush, isolation and long-history benchmark took 34.649 s wall time and 34.906 s process CPU, including the client harness. These are local measurements under the final regression run conditions. Separately instrumented feature-only CPU, sampled queue waits and peak memory were NOT RUN.

Run `python -m pytest -q -s tests/test_qa_http.py` for the local benchmarks and `python tests/run_http_suite.py --parallel 5` for the full HTTP fixture replay. Public Render throughput and readiness remain BLOCKED pending a known deployment URL. Live compiler timing is in [Compiler evaluation](COMPILER_EVALUATION.md).
