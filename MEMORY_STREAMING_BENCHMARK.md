# Exact streaming top-k: measured local retrieval comparison

Measured January 1, 2027, on the actual `VectorMemory.search` method before and after the bounded streaming change. This is a paired comparison on the **same fictional databases and queries**, not a comparison against the separate [historical retrieval benchmark](MEMORY_BENCHMARK.md).

- Baseline: commit `af75eeb20f560256e57219ea18125db112b25152`, `core/memory.py` Git blob `6132b66537699757c6bde0e11bc302bc19e51228`.
- Streaming candidate: `core/memory.py` Git blob `2d2d34948b6a9ab5b3d569ec7b099f279646054e`, integrated in commit `f71aced367c8831e68a29edc4be1e71fe9ea562e`.
- Actual local native Python 3.12.16, NumPy 2.3.5, SQLite 3.55.0, Linux. Recorded environment receipt identifies AMD EPYC 9V74 (9 logical CPUs observed in the preceding benchmark, not re-measured in this comparison). Single-thread BLAS configuration requested; host load, CPU frequency and OS cache not controlled.

## Search wall time

| Rows × dimensions | Baseline p50 / p95 (ms) | Streaming p50 / p95 (ms) | Paired median reduction (descriptive 95% interval) | Faster pairs |
|---|---:|---:|---:|---:|
| 1,000 × 128 | 85.35 / 103.80 | 82.52 / 99.10 | 8.76% (−3.62%, 18.75%) | 14/20 |
| 5,000 × 128 | 449.02 / 539.10 | 394.68 / 516.23 | 7.24% (1.67%, 11.27%) | 15/20 |
| 5,000 × 384 | 802.50 / 1,340.11 | 801.71 / 822.18 | 4.01% (−1.87%, 12.07%) | 8/12 |

These are 20, 20 and 12 within-process pairs after three discarded warmups per implementation. Each pair alternates baseline/candidate order. Each search opens its own SQLite connection. p50 is the median; p95 uses nearest rank; per-pair reduction is `(baseline − candidate) / baseline × 100`, then median, with a seeded 4,000-resample descriptive percentile interval on paired reductions. A modest improvement is observed in the 5,000×128 fixture; the other intervals cross zero, and no general speedup is established. The large 384-dimensional p95 change has only 12 pairs and should not be interpreted as a reliable tail-latency guarantee.

## Isolated memory

| Rows × dimensions | Baseline median sampled RSS peak (KiB) | Streaming median sampled RSS peak (KiB) | Observed reduction | Separate Python allocation peak (baseline → streaming, bytes) |
|---|---:|---:|---:|---:|
| 5,000 × 128 | 43,242 | 28,236 | 34.7% | 15,282,458.5 → 14,920 |
| 5,000 × 384 | 67,596 | 28,318 | 58.1% | 40,155,032.5 → 36,496.5 |

RSS values are medians of four fresh, isolated query children per variant, using approximately 2 ms polling of Linux `/proc/<child>/status` from readiness to query completion. Raw initial RSS, sampled peak/increment and `VmHWM` before/after are retained; sampling can miss peaks and kernel accounting may differ between observations. The two separate traced child queries per variant report `tracemalloc` tracked Python allocations, not total process memory or native NumPy allocations. These small-sample results support lower transient retrieval memory on the measured fixtures, not a universal memory ceiling. The exploratory `resource.getrusage(...).ru_maxrss` phase inherited a parent high-water and was invalid; it is explicitly excluded from the published memory numbers and the reproduction runner.

## Correctness and fixture scope

| Records × dimensions | SQLite bytes | Invalid entries deliberately included |
|---|---:|---:|
| 1,000 × 128 | 4,194,304 | 9 |
| 5,000 × 128 | 20,844,544 | 56 |
| 5,000 × 384 | 41,168,896 | 56 |

The seeded independent fixture uses varied vectors, eight exact duplicate score ties, malformed JSON, wrong-dimensional rows and zero vectors. Across six requested limits (1, 3, 5, 8, 50 and 350), each implementation returned exactly the same ordered results. Scores and top-set membership were also verified against an independent `math.fsum` cosine reference within `1e-12` tolerance; exact stable baseline order governs mathematical cutoff ties. Both SQLite file bytes and logical table digests remained unchanged in the timing run. The isolated query workers also verified identical results. The pre-existing 10 regression tests and new [three streaming regressions](tests/offline_vector_memory_streaming_gate.py) passed on both blobs, including reopening after a fixture update and invalid input coverage. Provider request attempts: 0. No personal memory records, live embedding service, installation or whole-app runtime were used.

The change streams SQLite results and retains only k best rows with stable SQL-position tie-breaking. It still scans and JSON-decodes all stored embeddings. See the [current architecture](MEMORY_ARCHITECTURE.md) and [raw timing and memory samples](benchmarks/streaming-topk-results-2027-01-01.json). No claim about relevance, true cold-disk latency, security/privacy, production deployment or full assistant memory usage is supported.

## Reproduce locally

A Linux environment with Python and NumPy already installed is sufficient. Prepare the exact two source modules from the checked-out repository (the commands below use Git objects already available locally). The runner checks their Git blob hashes before import, then uses only generated temporary fictional databases and a fail-fast HTTP stub. Approximately 64 MiB of fixture database files plus temporaries are generated; choose a writable temporary directory with headroom.

```bash
mkdir -p /tmp/synapse-reviewed-sources
# Use a new scratch directory/filenames if these already exist.
git show af75eeb20f560256e57219ea18125db112b25152:core/memory.py > /tmp/synapse-reviewed-sources/baseline.py
git show f71aced367c8831e68a29edc4be1e71fe9ea562e:core/memory.py > /tmp/synapse-reviewed-sources/streaming.py
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  python3 benchmarks/benchmark_streaming_topk.py \
  --baseline-source /tmp/synapse-reviewed-sources/baseline.py \
  --candidate-source /tmp/synapse-reviewed-sources/streaming.py \
  --output /tmp/synapse-streaming-new-results.json
```

Use a new output filename; add `--verify-sources-only` for a hash-only preflight without measurements, or `--scratch /path/to/writable/temporary-directory` for a different scratch volume. The committed runner consolidates the two original measured harnesses and drops the invalid preliminary RSS phase; the raw samples are from the original successful paired/isolated runs, not a second full run of the consolidated wrapper.
