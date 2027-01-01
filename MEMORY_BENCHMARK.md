# Native vector memory retrieval benchmark (historical baseline)

**Historical result:** the measured module is the pre-streaming blob; this is not a current-source performance result. The [paired streaming benchmark](MEMORY_STREAMING_BENCHMARK.md) separately reports the newer implementation. Raw historical samples are unchanged.

Measured **January 1, 2027** against the actual local `VectorMemory.search` implementation. The fixtures are deterministic fictional 128-dimensional vectors, not real memories or model outputs. The benchmark substitutes a fixed query vector, blocks HTTP and does not call an embedding provider, open personal messages or initialize the complete assistant.

## Observed wall-clock retrieval time

| Records (128-dimensional) | Fresh worker process p50 / p95 (ms) | Search only in fresh worker p50 / p95 (ms) | Repeated search p50 / p95 (ms) |
|---:|---:|---:|---:|
| 100 | 213.70 / 279.94 | 9.25 / 19.36 | 7.22 / 12.13 |
| 1,000 | 190.46 / 283.09 | 69.44 / 99.89 | 61.23 / 67.54 |
| 5,000 | 550.66 / 631.32 | 383.40 / 469.89 | 293.47 / 404.36 |

| Fictional records | SQLite bytes | Vector JSON bytes | Top-5 result JSON bytes |
|---:|---:|---:|---:|
| 100 | 421,888 | 241,368 | 506 |
| 1,000 | 4,231,168 | 2,503,762 | 506 |
| 5,000 | 21,151,744 | 12,558,803 | 506 |

Each query returned the top five results, verified against an independent cosine ranking of the generated vectors. The same five deliberately high-similarity synthetic candidates remain at the top of all three fixture sizes; the actual source still reads and scores the full joined rows. Results were byte-identical in this run after canonical local JSON serialization, and both logical row hashes and SQLite file bytes remained unchanged. Provider request attempts: **0**.

## Environment and method

- AMD EPYC 9V74 80-Core Processor, 9 logical CPUs visible to the process; Linux-6.18.64-x86_64-with-glibc2.41.
- CPython 3.12.16, NumPy 2.3.5, SQLite 3.55.0; `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1` requested before import.
- Source commit `9e9354024ce45a445339976cd2df93416357a117`, exact memory module Git blob `6132b66537699757c6bde0e11bc302bc19e51228`. The harness stages that one module and refuses different source until reviewed. It does not install/launch Synapse.
- For each sized fixture: six fresh Python worker processes, each running a query. Process wall time includes imports, constructor, search, JSON serialization and exit. The worker independently measures time around the actual search method only.
- Twenty repeated searches per fixture following three discarded warmups in one local instance. Each search still opens its own SQLite connection; timing includes JOIN/fetch, JSON decoding, NumPy normalization/dot product and sort. Independent result verification occurs outside the timed interval.
- `perf_counter_ns`; p50 is median, p95 is nearest rank. With six fresh samples, p95 is the maximum. Operating-system page caches and host scheduling/frequency were not controlled; fresh-worker measurements do not imply a cold disk cache.

Repeated retrieval grew from 7.22 to 293.47 ms median across these bounded fixtures. The larger fixture also stored more JSON data. The fresh-process total was not monotonic between the first two sizes, owing to process/host variability in this one run; no speedup, linear-scaling guarantee or cross-machine comparison is claimed. The benchmark is wall-clock only, not model/embedding latency, relevance, privacy/security, native app/package readiness, or memory footprint. See [raw samples and fixture/result hashes](benchmarks/results-2027-01-01.json).

## Reproduce

Use the reviewed source checkout and a local Python environment with NumPy already installed. The benchmark itself needs no external provider or network dependency; it explicitly substitutes a fail-fast requests module and fictional query.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  python3 benchmarks/benchmark_vector_memory.py \
  --repo /path/to/reviewed/Synapse \
  --output /path/to/new-memory-benchmark.json \
  --fresh-runs 6 --warm-runs 20
```

Choose a new output filename. Optional `--scratch /path/to/writable/temp-directory` selects temporary storage. All three fixture databases are generated locally and removed when the benchmark completes. The harness never uses the default personal memory path.
