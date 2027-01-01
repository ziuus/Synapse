"""Reproduce the measured offline history-search path on fictional local SQLite only."""

from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
from hashlib import sha1, sha256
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
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
SOURCE_BLOBS = {
    "main.py": "bfce91b3ba23a423d1c50efdff5e83228df66189",
    "interfaces/__init__.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "interfaces/db.py": "9cae5803d73165cd869903d30abe0e7e76833e50",
    "interfaces/history_search.py": "fda128421d5f300671f9163ff6f8bf07b5253fa8",
}
MEASURED_BASE = "b878d552042b3e8003d923d8f5014bf849c1a85a"
SIZES = (1000, 10000, 50000)
SESSIONS = 25
PROCESS_SAMPLES = 12
STEADY_SAMPLES = 30


def git_blob(data):
    return sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def verify_sources():
    actual = {name: git_blob((ROOT / name).read_bytes()) for name in SOURCE_BLOBS}
    if actual != SOURCE_BLOBS:
        raise RuntimeError("Historical benchmark requires the recorded source blobs. "
                           "Review current code and update the benchmark for a new measurement.")
    return actual


def synthetic_id(value):
    return str(UUID(int=value, version=4))


def session_id(index):
    return synthetic_id(1_000_000 + index)


def message_rows(count):
    for i in range(count):
        d = date(2026, 1, 1) + timedelta(days=(i // 4) % 28)
        # Ties are deliberate; IDs provide the deterministic secondary order.
        stamp = f"{d.isoformat()} 09:{(i // 4) % 60:02d}:00"
        length = (256, 512, 1024)[i % 3]
        ordinary = (f"fictional note {i:06d}: sample orchard report; " * 40)[:length]
        content = ordinary + (" needle-café" if i % 17 == 0 else "")
        yield (synthetic_id(i + 1), session_id(i % SESSIONS),
               "user" if i % 2 == 0 else "assistant", content, None, 0.0, stamp)


def isolated_env(home):
    env = {key: value for key, value in os.environ.items()
           if key in ("PATH", "SYSTEMROOT", "WINDIR", "LC_ALL")}
    env.update(HOME=str(home), USERPROFILE=str(home), TMPDIR=str(home),
               TEMP=str(home), TMP=str(home), PYTHONPATH=str(ROOT),
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PYTHONIOENCODING="utf-8")
    return env


def create_fixture(home, count):
    env = isolated_env(home)
    # Run the original schema initializer only in a unique, empty fixture cwd.
    subprocess.run([sys.executable, "-c",
                    "from pathlib import Path; from interfaces import db; "
                    "assert db.DB_PATH.resolve() == Path('data/synapse.db').resolve()"],
                   env=env, cwd=home, check=True, capture_output=True, timeout=30)
    path = home / "data" / "synapse.db"
    assert path.resolve().parent == (home / "data").resolve()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executemany("INSERT INTO sessions(id,title,role,created_at,updated_at) VALUES(?,?,?,?,?)",
                         ((session_id(i), f"Fictional session {i}", "generalist",
                           "2026-01-01 00:00:00", "2026-01-28 00:00:00")
                          for i in range(SESSIONS)))
        conn.executemany("INSERT INTO messages(id,session_id,role,content,model,latency,created_at)"
                         " VALUES(?,?,?,?,?,?,?)", message_rows(count))
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == count
    return path, env


def expected_rows(count, query, filters):
    # Independent Python literal matching, ordering and excerpt semantics.
    matches = []
    for id_, sid, role, content, _, _, stamp in message_rows(count):
        if filters.get("session_id") is not None and sid != filters["session_id"]:
            continue
        if filters.get("role") is not None and role != filters["role"]:
            continue
        if filters.get("from_date") is not None and stamp[:10] < filters["from_date"]:
            continue
        if filters.get("to_date") is not None and stamp[:10] > filters["to_date"]:
            continue
        position = content.find(query)
        if position < 0:
            continue
        start = max(0, position - 32)
        matches.append({"id": id_, "session_id": sid, "role": role,
                        "created_at": stamp, "excerpt": content[start:start+320]})
    matches.sort(key=lambda item: item["id"])
    matches.sort(key=lambda item: item["created_at"], reverse=True)
    offset = filters.get("offset", 0)
    return matches[offset:offset + filters.get("limit", 20)]


def cli_args(path, query, filters):
    args = [sys.executable, str(ROOT / "main.py"), "--search-history", query,
            "--history-db", str(path)]
    if filters.get("session_id") is not None:
        args += ["--session-id", filters["session_id"]]
    else:
        args += ["--all-sessions"]
    for field, flag in (("role", "--history-role"), ("from_date", "--from-date"),
                        ("to_date", "--to-date"), ("limit", "--history-limit"),
                        ("offset", "--history-offset")):
        if field in filters:
            args += [flag, str(filters[field])]
    return args


def elapsed_ms(start):
    return (time.perf_counter_ns() - start) / 1e6


def summarize(samples):
    ordered = sorted(samples)
    return {"n": len(samples), "p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[math.ceil(0.95 * len(ordered))-1], 3),
            "samples_ms": [round(value, 3) for value in samples]}


def file_digest(path):
    digest = sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cpu_description():
    # Linux host metadata only, not a user machine or a hardware benchmark.
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def main():
    sources = verify_sources()
    path = ROOT / "interfaces" / "history_search.py"
    spec = importlib.util.spec_from_file_location("history_search_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    workloads = (
        ("one_session_rare", "needle-café", {"session_id": session_id(0), "limit": 20}),
        ("all_sessions_dense_page", "fictional", {"all_sessions": True, "limit": 20, "offset": 100}),
        ("all_sessions_filtered", "needle-café", {"all_sessions": True,
            "role": "user", "from_date": "2026-01-08", "to_date": "2026-01-20", "limit": 20}),
        ("all_sessions_no_match", "never-present-67892", {"all_sessions": True, "limit": 20}),
    )
    measurements = []
    for count in SIZES:
        with tempfile.TemporaryDirectory(prefix="synapse-history-benchmark-") as directory:
            home = Path(directory).resolve()
            db, env = create_fixture(home, count)
            before = file_digest(db)
            sidecars_before = sorted(p.name for p in db.parent.iterdir())
            fixture = {"messages": count, "sessions": SESSIONS,
                       "database_bytes": db.stat().st_size,
                       "queries": []}
            for name, query, filters in workloads:
                expected = expected_rows(count, query, filters)
                # One untimed correctness/warm-cache check per workload.
                measured = module.search_messages(db, query, **filters)
                assert measured == expected, (count, name, "steady warmup")
                command = cli_args(db, query, filters)
                result = subprocess.run(command, cwd=home, env=env, capture_output=True,
                                        encoding="utf-8", timeout=15)
                assert result.returncode == 0 and not result.stderr, (count, name, "CLI warmup")
                assert json.loads(result.stdout) == expected, (count, name, "CLI warmup results")
                steady = []
                for _ in range(STEADY_SAMPLES):
                    start = time.perf_counter_ns()
                    result = module.search_messages(db, query, **filters)
                    steady.append(elapsed_ms(start))
                    assert result == expected, (count, name, "steady results")
                processes = []
                for _ in range(PROCESS_SAMPLES):
                    start = time.perf_counter_ns()
                    result = subprocess.run(command, cwd=home, env=env, capture_output=True,
                                            encoding="utf-8", timeout=15)
                    processes.append(elapsed_ms(start))
                    assert result.returncode == 0 and not result.stderr, (count, name, "CLI results")
                    assert json.loads(result.stdout) == expected, (count, name, "CLI result rows")
                fixture["queries"].append({"name": name, "expected_result_rows": len(expected),
                    "steady_new_connection": summarize(steady), "fresh_cli_process": summarize(processes)})
            assert file_digest(db) == before, "The synthetic database bytes changed"
            fixture["database_sha256_unchanged"] = True
            fixture["directory_entries_unchanged"] = sorted(p.name for p in db.parent.iterdir()) == sidecars_before
            measurements.append(fixture)
    print(json.dumps({
        "base_commit": MEASURED_BASE, "source_blobs": sources,
        "environment": {"system": platform.platform(), "architecture": platform.machine(),
                        "cpu_model_reported": cpu_description(), "logical_cpu_count": os.cpu_count(),
                        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "method": "25 fictional sessions, 256/512/1024-character notes, fixed Unicode rare marker, "
                  "timestamp ties, one warmup per case outside timing. Steady process opens a new "
                  "read-only connection each call. Fresh CLI includes process startup and JSON output. "
                  "OS cache not flushed. Median and nearest-rank p95. All outputs verified "
                  "against an independent Python reference after each sample. No provider or real DB.",
        "results": measurements,
    }, indent=2))


if __name__ == "__main__":
    main()
