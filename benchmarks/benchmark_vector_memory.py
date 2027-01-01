#!/usr/bin/env python3
"""Measure actual local Synapse VectorMemory.search with fictional vectors only."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import types

import numpy as np

COMMIT = "9e9354024ce45a445339976cd2df93416357a117"
BLOB = "6132b66537699757c6bde0e11bc302bc19e51228"
COUNTS = (100, 1000, 5000)
DIMENSIONS = 128
LIMIT = 5
SEED = 20270101
QUERY = np.zeros(DIMENSIONS, dtype=np.float64)
QUERY[0] = 1.0
REQUESTS_ATTEMPTS = 0


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blob(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def load_local(source):
    """Only allow the reviewed memory module; prevent the default HTTP provider."""
    if blob(source.read_bytes()) != BLOB:
        raise RuntimeError("Review the exact memory module source first")
    requests = types.ModuleType("requests")
    def forbidden(*args, **kwargs):
        global REQUESTS_ATTEMPTS
        REQUESTS_ATTEMPTS += 1
        raise AssertionError("HTTP is prohibited in this benchmark")
    requests.post = forbidden
    # Explicit fixture substitution even if requests happens to be installed.
    sys.modules["requests"] = requests
    spec = importlib.util.spec_from_file_location("synapse_memory_bench_module", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    class SyntheticQueryMemory(module.VectorMemory):
        def get_embedding(self, text, model="fixture"):
            if text != "fictional-query":
                raise RuntimeError("Unexpected fixture input")
            return QUERY.copy()
    return SyntheticQueryMemory


def fixture(db_path, count):
    rng = np.random.default_rng(SEED)
    vectors = rng.standard_normal((count, DIMENSIONS))
    # Deliberate high-similarity candidates ensure a meaningful top-5 ranking.
    # All remaining vectors are seeded synthetic noise, not model embeddings.
    for i, ratio in enumerate((0.0, 0.1, 0.2, 0.35, 0.5)):
        vectors[i] = 0
        vectors[i, 0] = 1.0
        vectors[i, 1] = ratio
    enc = [json.dumps(v.tolist(), allow_nan=False, separators=(",", ":")) for v in vectors]
    ids = [f"fictional-{i:05}" for i in range(count)]
    roles = ["fixture-user" if i % 2 else "fixture-assistant" for i in range(count)]
    conn = sqlite3.connect(db_path)
    with conn:
        conn.executescript("""
            CREATE TABLE messages (id TEXT PRIMARY KEY, content TEXT NOT NULL, role TEXT NOT NULL);
            CREATE TABLE embeddings (
                message_id TEXT PRIMARY KEY, vector TEXT,
                FOREIGN KEY (message_id) REFERENCES messages (id)
            );
            """)
        conn.executemany("INSERT INTO messages VALUES (?, ?, ?)",
                         [(i, f"Fictional record {i}", role) for i, role in zip(ids, roles)])
        conn.executemany("INSERT INTO embeddings VALUES (?, ?)", zip(ids, enc))
    conn.close()
    # Independent cosine reference: query has just its first coordinate set;
    # reference similarity = first component / vector norm, computed in
    # float64 independently of the actual search path.
    sim = vectors[:, 0] / np.sqrt(np.sum(vectors*vectors, axis=1))
    selected = sorted(range(count), key=lambda i: (-float(sim[i]), ids[i]))[:LIMIT]
    expected = [{"content": f"Fictional record {ids[i]}", "role": roles[i],
                 "similarity": float(np.clip(sim[i], -1, 1))} for i in selected]
    vector_bytes = sum(len(x.encode()) for x in enc)
    return expected, vector_bytes


def snapshot(db_path):
    """Hash fixture rows without treating database bytes as a privacy test."""
    h = hashlib.sha256()
    counts = {}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    with conn:
        for table, key in (("messages","id"),("embeddings","message_id")):
            count = 0
            h.update(table.encode() + b"\0")
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY {key}"):
                h.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()+b"\n")
                count += 1
            counts[table] = count
    conn.close()
    return counts, h.hexdigest()


def check_results(found, expected):
    if len(found) != LIMIT:
        raise RuntimeError("Unexpected top-k length")
    for a, b in zip(found, expected):
        if (a["content"] != b["content"] or a["role"] != b["role"] or
                not math.isclose(a["similarity"], b["similarity"], rel_tol=1e-12, abs_tol=1e-12)):
            raise RuntimeError("Actual retrieval did not match independent cosine ranking")


def timed_search(memory):
    start = time.perf_counter_ns()
    found = memory.search("fictional-query", LIMIT)
    stop = time.perf_counter_ns()
    return round((stop-start)/1_000_000, 6), found


def summarize(samples):
    ordered = sorted(samples)
    return {"n":len(samples), "p50_ms":round(statistics.median(ordered),6),
            "p95_ms":ordered[math.ceil(.95*len(ordered))-1],
            "min_ms":ordered[0], "max_ms":ordered[-1], "samples_ms":samples}


def clean_env(home):
    # Explicit offline process environment and one NumPy/BLAS worker thread.
    return {"HOME":str(home),"PATH":os.defpath,"LC_ALL":"C.UTF-8","TZ":"UTC",
            "PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1",
            "OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1"}


def worker(source, db_path):
    kind = load_local(source)
    memory = kind(str(db_path))  # Explicit fixture path; never the default.
    elapsed, found = timed_search(memory)
    if REQUESTS_ATTEMPTS:
        raise RuntimeError("Unexpected requests access")
    print(json.dumps({"search_ms":elapsed,"found":found},separators=(",", ":")))


def benchmark_one(source, root, count, fresh_runs, warm_runs):
    root.mkdir()
    db = root/"fictional-memory.sqlite"
    home = root/"home"
    home.mkdir()
    expected, vector_bytes = fixture(db,count)
    before = snapshot(db)
    db_bytes = db.stat().st_size
    file_sha_before = sha(db.read_bytes())
    env = clean_env(home)
    fresh_process, fresh_search = [], []
    output_ref = None
    for _ in range(fresh_runs):
        t0 = time.perf_counter_ns()
        proc = subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),
                               "--worker",str(source),str(db)],
                              env=env,cwd=root,stdin=subprocess.DEVNULL,
                              capture_output=True,check=True,timeout=60)
        t1 = time.perf_counter_ns()
        data = json.loads(proc.stdout)
        check_results(data["found"],expected)
        current = json.dumps(data["found"],separators=(",", ":")).encode()
        if output_ref is not None and current != output_ref:
            raise RuntimeError("Unexpected non-deterministic top-k result")
        output_ref = current
        fresh_process.append(round((t1-t0)/1_000_000,6))
        fresh_search.append(data["search_ms"])
    memory = load_local(source)(str(db))
    warm = []
    for i in range(warm_runs+3):
        elapsed,found = timed_search(memory)
        check_results(found,expected)
        current = json.dumps(found,separators=(",", ":")).encode()
        # NumPy/BLAS configuration should match; identical output is part of
        # this measured run, not a cross-platform reproducibility guarantee.
        if current != output_ref:
            raise RuntimeError("Unexpected result change in repeated search")
        if i>=3:
            warm.append(elapsed)
    after = snapshot(db)
    if before != after or list(home.iterdir()) or REQUESTS_ATTEMPTS:
        raise RuntimeError("Fixture rows changed or forbidden data access occurred")
    return {"fixture":{"messages":before[0]["messages"],"embeddings":before[0]["embeddings"],
                       "dimensions":DIMENSIONS,"sqlite_file_bytes":db_bytes,
                       "vector_json_bytes":vector_bytes,"logical_rows_sha256":before[1],
                       "logical_rows_unchanged":True,
                       "sqlite_file_bytes_unchanged":sha(db.read_bytes())==file_sha_before},
            "top_k":{"k":LIMIT,"canonical_json_bytes":len(output_ref),"sha256":sha(output_ref),
                     "verified_independent_reference":True,"result":json.loads(output_ref)},
            "fresh_process_wall":summarize(fresh_process),
            "fresh_process_search_only":summarize(fresh_search),
            "repeated_search":summarize(warm)}


def hardware():
    cpu = platform.processor()
    try:
        cpu = next(line.partition(":")[2].strip()
                   for line in Path("/proc/cpuinfo").read_text().splitlines()
                   if line.startswith("model name"))
    except (OSError,StopIteration):
        pass
    def optional(path):
        try:
            return Path(path).read_text().strip()
        except OSError:
            return None
    return {"os":platform.platform(),"cpu_model":cpu or None,"logical_cpu_count":os.cpu_count(),
            "affinity_cpu_count":len(os.sched_getaffinity(0)) if hasattr(os,"sched_getaffinity") else os.cpu_count(),
            "cgroup_cpu_max":optional("/sys/fs/cgroup/cpu.max"),"cgroup_memory_max_bytes":optional("/sys/fs/cgroup/memory.max"),
            "python":platform.python_version(),"numpy":np.__version__,"sqlite":sqlite3.sqlite_version,
            "blas_threads_requested":{k:os.environ.get(k) for k in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS")}}


def main(argv=None):
    # Internal benchmark worker, not a product CLI.
    args = sys.argv[1:] if argv is None else argv
    if args and args[0]=="--worker":
        if len(args)!=3:
            raise RuntimeError("Invalid internal worker invocation")
        worker(Path(args[1]),Path(args[2]))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,required=True,help="Reviewed source checkout")
    parser.add_argument("--output",type=Path,required=True,help="New JSON output path")
    parser.add_argument("--fresh-runs",type=int,default=6)
    parser.add_argument("--warm-runs",type=int,default=20)
    parser.add_argument("--scratch",type=Path,help="Existing writable temporary parent")
    opt = parser.parse_args(args)
    if not 3<=opt.fresh_runs<=30 or not 5<=opt.warm_runs<=100 or opt.output.exists():
        parser.error("bounded samples and new output required")
    if any(os.environ.get(k)!="1" for k in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS")):
        parser.error("set OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 before running")
    repo = opt.repo.resolve(strict=True)
    original = (repo/"core/memory.py").resolve(strict=True)
    if not original.is_relative_to(repo) or blob(original.read_bytes())!=BLOB:
        parser.error("review the exact measured memory source before running")
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(prefix="synapse-memory-bench-",dir=opt.scratch) as tmp:
        root = Path(tmp).resolve()
        source = root/"memory.py"
        source.write_bytes(original.read_bytes())
        measured = {str(n):benchmark_one(source,root/f"fixture-{n}",n,opt.fresh_runs,opt.warm_runs)
                    for n in COUNTS}
    result = {"format":"synapse-local-vector-retrieval-benchmark-v1","source_commit":COMMIT,"source_blob":BLOB,
              "started_utc":started,"completed_utc":datetime.now(timezone.utc).isoformat(),
              "scope":"actual VectorMemory.search over fictional SQLite JSON vectors and NumPy; synthetic query substitution and requests deny fixture, no provider or real user memory; not whole app/package",
              "environment":hardware(),
              "method":{"seed":SEED,"dimensions":DIMENSIONS,"k":LIMIT,"clock":"perf_counter_ns",
                        "fresh_wall":"new Python process through JSON stdout/exit; includes imports, constructor, retrieval and serialization",
                        "fresh_search":"same fresh worker, timer around actual search method only",
                        "repeated_search":"one instantiated memory per sized fixture; three discarded warmups; each search opens its own SQLite connection; timer excludes verification",
                        "p50":"median","p95":"nearest rank ceil(.95*n)",
                        "query":"fixed synthetic 128-D unit basis vector via subclass; requests import replaced with fail-fast stub"},
              "workloads":measured,"provider_request_attempts":REQUESTS_ATTEMPTS,
              "limits":"wall-clock only; synthetic vector dimension, no model/embedding latency or relevance, actual records, privacy/security, memory footprint, cross-machine speed, package or desktop readiness claim"}
    with opt.output.open("x",encoding="utf-8") as out:
        json.dump(result,out,indent=2)
        out.write("\n")
    print(json.dumps({k:{m:{"p50":v[m]["p50_ms"],"p95":v[m]["p95_ms"]}
                          for m in ("fresh_process_wall","fresh_process_search_only","repeated_search")}
                      for k,v in measured.items()},indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
