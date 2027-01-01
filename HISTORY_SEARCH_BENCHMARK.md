# Offline literal history search: measured scaling

This benchmark measures the optional local history CLI, **not** vector retrieval, model inference, Web search, Web UI performance, or the full assistant. It does not establish a speedup or a privacy/security claim. The existing vector-memory benchmarks remain separate.

Measured source: commit `b878d552042b3e8003d923d8f5014bf849c1a85a`; the runner verifies the exact production `main.py`, `interfaces/db.py`, `interfaces/history_search.py` and package-initializer Git blobs recorded in the [raw measurements](benchmarks/history-search-results-2027-01-01.json). New code needs its own reviewed measurement.

## Actual execution path

```mermaid
flowchart LR
    A["main.py --search-history"] --> B["history_search.run: validate query and explicit scope"]
    B --> C["SQLite existing database, mode=ro and query_only"]
    C --> D["Join canonical messages + sessions; literal instr, role/date/scope filters"]
    D --> E["Sort timestamp DESC, message ID ASC; limit/offset; bounded excerpt"]
    E --> F["JSON receipt to stdout"]
```

There is no provider call, embedding, persistent index or secondary stored copy of message text in this measured path. It reads existing local rows, ignores orphans, and uses a best-effort five-second query deadline. Offset pages can shift if records change between calls.

## Observed measurements

Shared Linux x86_64 test host, AMD EPYC 9V74 reported by the host, 9 visible logical CPUs, Python 3.13.5, SQLite 3.46.1. These results are not measurements of a separate end-user device. Each fixture has 25 synthetic sessions and deterministic 256/512/1024-character notes, Unicode literal hits and tied timestamps. DB sizes were 905,216 bytes (1K), 8,757,248 bytes (10K), 43,646,976 bytes (50K).

Each case has 30 in-process samples (new read-only SQLite connection each call) and 12 fresh CLI process samples (startup, query and serialized JSON output), with one untimed warmup each. OS caches were not flushed. p50 is the median; p95 is nearest-rank (with 12 samples it is the largest observed CLI sample). Values are milliseconds.

|Messages|Workload|Steady p50 / p95|Fresh CLI p50 / p95|Rows returned|
|---:|---|---:|---:|---:|
|1,000|One session, rare literal|2.059 / 5.111|104.736 / 149.360|3|
|1,000|All sessions, dense page (offset 100)|2.583 / 6.131|124.220 / 189.493|20|
|1,000|All sessions, role/date + rare literal|3.420 / 8.038|96.199 / 171.149|14|
|1,000|All sessions, no match|2.317 / 6.099|80.373 / 228.454|0|
|10,000|One session, rare literal|16.485 / 22.935|67.690 / 78.074|20|
|10,000|All sessions, dense page (offset 100)|9.217 / 13.616|64.406 / 111.073|20|
|10,000|All sessions, role/date + rare literal|14.863 / 21.185|96.858 / 125.908|20|
|10,000|All sessions, no match|14.575 / 27.183|111.124 / 147.268|0|
|50,000|One session, rare literal|78.550 / 187.989|157.723 / 222.840|20|
|50,000|All sessions, dense page (offset 100)|39.738 / 69.210|109.916 / 147.383|20|
|50,000|All sessions, role/date + rare literal|60.633 / 83.332|127.886 / 184.552|20|
|50,000|All sessions, no match|64.056 / 106.817|153.500 / 219.358|0|

All 504 timed outputs and 24 warmup outputs matched an independent Python literal-search, ordering and excerpt reference. The synthetic database hash and data-directory entry list remained unchanged in every fixture. The benchmark timed the real search function and CLI, not a replacement query. It did not test historical real records or concurrent writers.

At 50K messages the observed fresh-process p95 was at most 222.840 ms, and the in-process p95 was at most 187.989 ms. No query exceeded the existing deadline. There is no demonstrated need to add a persistent plaintext index at this scale. The smallest CLI cases had overlapping or higher startup samples due to shared-host variability. Do not infer speedups by comparing those cases, or extrapolate these measurements to untested database sizes/disks/concurrency. The source path can scan messages, so users can narrow the request by session/date and should test larger real-world deployments separately.

## Reproduce

Use the recorded source revision/code blobs. From this repository, with standard-library Python 3.11 or newer:

```bash
python -B benchmarks/benchmark_history_search.py > history-search-results-local.json
```

The harness uses a fresh temporary directory per size, initializes the exact canonical schema in a controlled subprocess, and bulk inserts only fictional records before timings. It does not open the repository’s existing `data/synapse.db`, launch a server, load a provider or use any account. It removes its own temporary fixtures; the measurement is printed to stdout. See the [runner](benchmarks/benchmark_history_search.py) and [raw samples](benchmarks/history-search-results-2027-01-01.json).
