import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import types
import selectors
import numpy as np

ATTEMPTS=0
def forbidden(*a, **k):
    global ATTEMPTS
    ATTEMPTS += 1
    raise AssertionError("No HTTP")
sys.modules["requests"]=types.SimpleNamespace(post=forbidden)

def load(path, query):
    spec=importlib.util.spec_from_file_location("mem_"+path.parent.parent.name,path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    class Fixture(m.VectorMemory):
        def get_embedding(self, text, model="fixture"):
            assert text=="fictional-heldout"
            return query
    return Fixture

def sha(b):return hashlib.sha256(b).hexdigest()
def blob(b):return hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()
def fixture(path,n,d):
    rng=np.random.default_rng(982731+n+d)
    query=rng.standard_normal(d)
    vectors=rng.standard_normal((n,d))
    # Exact ties from identical copies, separated in SQL order.
    for i in (0,17,49,82,115,148,180,210):
        vectors[i]=query
    data=[];valid=[]
    for i,v in enumerate(vectors):
        ident=f"heldout-{i:06}"
        if i>210 and i%257==0:
            raw="invalid json"
        elif i>210 and i%263==0:
            raw=json.dumps([1.,0.])
        elif i>210 and i%269==0:
            raw=json.dumps([0.]*d)
        else:
            raw=json.dumps(v.tolist(),allow_nan=False,separators=(",",":"));valid.append((ident,v.copy()))
        data.append((ident,raw))
    conn=sqlite3.connect(path)
    with conn:
        conn.executescript("CREATE TABLE messages(id TEXT PRIMARY KEY, content TEXT, role TEXT); CREATE TABLE embeddings(message_id TEXT PRIMARY KEY, vector TEXT, FOREIGN KEY(message_id) REFERENCES messages(id));")
        conn.executemany("INSERT INTO messages VALUES(?,?,?)",[(i,f"Fictional {i}","fixture") for i,_ in data])
        conn.executemany("INSERT INTO embeddings VALUES(?,?)",data)
    conn.close()
    q=[float(x) for x in query]
    qnorm=math.sqrt(math.fsum(x*x for x in q));qu=[x/qnorm for x in q]
    expected=[]
    for ident,v in valid:
        v=[float(x) for x in v];norm=math.sqrt(math.fsum(x*x for x in v))
        score=max(-1.,min(1.,math.fsum(a*(b/norm) for a,b in zip(qu,v))))
        expected.append((ident,score))
    expected=sorted(expected,key=lambda x:x[1],reverse=True)
    return q,expected,len(data)-len(valid)

def check(found,expected,k):
    assert len(found)==min(k,len(expected))
    for actual,(ident,score) in zip(found,expected[:k]):
        assert actual["content"]==f"Fictional {ident}", (actual,ident)
        assert actual["role"]=="fixture"
        assert math.isclose(actual["similarity"],score,rel_tol=1e-12,abs_tol=1e-12)

def snapshot(p):
    h=hashlib.sha256()
    c=sqlite3.connect(f"file:{p}?mode=ro",uri=True)
    for table in ("messages","embeddings"):
        for row in c.execute("SELECT * FROM "+table+" ORDER BY "+("id" if table=="messages" else "message_id")):
            h.update(json.dumps(row,ensure_ascii=False,separators=(",",":")).encode()+b"\n")
    c.close();return h.hexdigest()

def timed(mem,k=5):
    t=time.perf_counter_ns();r=mem.search("fictional-heldout",k);e=time.perf_counter_ns();return round((e-t)/1e6,6),r

def stats(a):
    b=sorted(a);return {"n":len(a),"p50_ms":round(statistics.median(b),6),"p95_ms":b[math.ceil(.95*len(b))-1],"min_ms":b[0],"max_ms":b[-1],"samples_ms":a}

def paired_ci(a,b):
    ds=[100*(x-y)/x for x,y in zip(a,b)]
    rng=random.Random(771)
    boot=sorted(statistics.median([ds[rng.randrange(len(ds))] for _ in ds]) for _ in range(4000))
    return {"paired_median_percent_reduction":statistics.median(ds),"bootstrap_percentile_95pct_interval":[boot[100],boot[3899]],
            "candidate_faster_pairs":sum(y<x for x,y in zip(a,b)),"paired_reductions_percent":ds}

def env(home):
    return {"PATH":os.defpath,"HOME":str(home),"LC_ALL":"C.UTF-8","TZ":"UTC","OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1","PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1"}

def evaluate(root,base,candidate,n,d,pairs):
    p=root/f"fixture-{n}-{d}";p.mkdir();home=p/"home";home.mkdir();db=p/"fictional.sqlite"
    query,expected,bad=fixture(db,n,d)
    qfile=p/"fictional-query.json";qfile.write_text(json.dumps(query));before=snapshot(db);beforebytes=sha(db.read_bytes())
    memories={"base":load(base,query)(str(db)),"candidate":load(candidate,query)(str(db))}
    # Exact baseline equality at varied top-k, including ties and almost-all rows.
    # Independent reference score order may differ by tiny roundoff for exact
    # duplicates; duplicated vectors have identical scores mathematically and
    # are created in original SQL order.
    for k in (1,3,5,8,50,min(n+2,350)):
        a=memories["base"].search("fictional-heldout",k);b=memories["candidate"].search("fictional-heldout",k)
        assert a==b,(n,d,k)
        # For mathematically tied floating scores, baseline exact order is the
        # controlling regression; reference score and item matching use
        # the top set, excluding cutoff ambiguities within tolerance.
        scores={f"Fictional {i}":s for i,s in expected}
        assert len(a)==min(k,len(expected))
        for row in a:
            assert math.isclose(row["similarity"],scores[row["content"]],rel_tol=1e-12,abs_tol=1e-12)
        ref_cut=expected[min(k,len(expected))-1][1]
        assert all(scores[x["content"]] >= ref_cut-1e-12 for x in a)
    expected_result=memories["base"].search("fictional-heldout",5)
    samples={"base":[],"candidate":[]}
    for _ in range(3):
        for name,m in memories.items():
            _,found=timed(m);assert found==expected_result
    for i in range(pairs):
        order=("base","candidate") if i%2==0 else ("candidate","base")
        for name in order:
            duration,found=timed(memories[name]);assert found==expected_result
            samples[name].append(duration)
    assert snapshot(db)==before and sha(db.read_bytes())==beforebytes and not ATTEMPTS
    return {"rows":n,"dimensions":d,"invalid_rows":bad,"sqlite_bytes":db.stat().st_size,"exact_baseline_and_independent_reference":True,
            "logical_and_physical_db_unchanged":True,"base":stats(samples["base"]),"candidate":stats(samples["candidate"]),
            "paired":paired_ci(samples["base"],samples["candidate"])}

def proc_mem(pid):
    values={}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith(("VmRSS:","VmHWM:")):
            k,v=line.split(":",1);values[k]=int(v.split()[0])
    return values

def peak_worker(source,db,qfile,trace):
    import tracemalloc
    q=json.loads(qfile.read_text());mem=load(source,q)(str(db))
    before=proc_mem(os.getpid())
    print(json.dumps({"ready":before}),flush=True)
    assert sys.stdin.readline()=="go\n"
    if trace:
        tracemalloc.start()
    found=mem.search("fictional-heldout",5)
    after=proc_mem(os.getpid())
    peak=None
    if trace:
        peak=tracemalloc.get_traced_memory()[1];tracemalloc.stop()
    assert not ATTEMPTS
    print(json.dumps({"found":found,"after":after,"tracemalloc_peak_bytes":peak}),flush=True)
    assert sys.stdin.readline()=="done\n"

def measure_peak(source,db,qfile,home,trace=False):
    env={"PATH":os.defpath,"HOME":str(home),"LC_ALL":"C.UTF-8","TZ":"UTC",
         "OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1","PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1"}
    p=subprocess.Popen([sys.executable,"-I","-B",str(Path(__file__).resolve()),"--peak-worker",
                        str(source),str(db),str(qfile),"1" if trace else "0"],
                       env=env,cwd=home,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
    try:
        with selectors.DefaultSelector() as s:
            s.register(p.stdout,selectors.EVENT_READ)
            assert s.select(timeout=30),"worker readiness timeout"
            first=json.loads(p.stdout.readline())["ready"]
            p.stdin.write("go\n");p.stdin.flush()
            sampled=[first["VmRSS"]];deadline=time.monotonic()+90
            while not s.select(timeout=.002):
                assert time.monotonic()<deadline,"worker query timeout"
                sampled.append(proc_mem(p.pid)["VmRSS"])
            data=json.loads(p.stdout.readline())
            sampled.append(proc_mem(p.pid)["VmRSS"])
            p.stdin.write("done\n");p.stdin.flush()
            assert p.wait(timeout=10)==0,p.stderr.read()
    finally:
        if p.poll() is None:
            p.kill();p.wait()
    return {"rss_start_kib":first["VmRSS"],"rss_sampled_peak_kib":max(sampled),
            "rss_sampled_increment_kib":max(sampled)-first["VmRSS"],
            "vmhwm_before_kib":first["VmHWM"],"vmhwm_after_kib":data["after"]["VmHWM"],
            "tracemalloc_peak_bytes":data["tracemalloc_peak_bytes"],"found":data["found"]}


BASE_BLOB = "6132b66537699757c6bde0e11bc302bc19e51228"
CANDIDATE_BLOB = "2d2d34948b6a9ab5b3d569ec7b099f279646054e"


def verify(source, expected):
    actual = blob(source.read_bytes())
    if actual != expected:
        raise ValueError(f"Source blob mismatch: expected {expected}, got {actual}")


def peak_results(root, base, candidate):
    data = {}
    for d in (128, 384):
        p = root / f"fixture-5000-{d}"
        db = p / "fictional.sqlite"
        q = p / "fictional-query.json"
        home = p / "home"
        before = snapshot(db), sha(db.read_bytes())
        expected = None
        row = {}
        for name, src in [("base", base), ("candidate", candidate)]:
            plain, trace = [], []
            for traced, n, out in [(False, 4, plain), (True, 2, trace)]:
                for _ in range(n):
                    r = measure_peak(src, db, q, home, traced)
                    got = r.pop("found")
                    if expected is None:
                        expected = got
                    assert got == expected
                    out.append(r)
            row[name] = {
                "normal_samples": plain, "traced_samples": trace,
                "median_sampled_rss_peak_kib": statistics.median(x["rss_sampled_peak_kib"] for x in plain),
                "median_sampled_rss_increment_kib": statistics.median(x["rss_sampled_increment_kib"] for x in plain),
                "median_vmhwm_after_kib": statistics.median(x["vmhwm_after_kib"] for x in plain),
                "median_tracemalloc_peak_bytes": statistics.median(x["tracemalloc_peak_bytes"] for x in trace),
            }
        assert (snapshot(db), sha(db.read_bytes())) == before
        data[str(d)] = row
    return data


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--peak-worker":
        source, db, qfile = map(Path, sys.argv[2:5])
        # The parent stages only these two exact modules in its temporary directory.
        verify(source, BASE_BLOB if source.parent.parent.name == "baseline" else CANDIDATE_BLOB)
        peak_worker(source, db, qfile, sys.argv[5] == "1")
        return
    parser = argparse.ArgumentParser(description="Reproduce the reviewed offline streaming top-k comparison on Linux")
    parser.add_argument("--baseline-source", type=Path, required=True)
    parser.add_argument("--candidate-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--verify-sources-only", action="store_true", help="Validate only the two exact blobs; do not run measurements")
    args = parser.parse_args()
    verify(args.baseline_source, BASE_BLOB)
    verify(args.candidate_source, CANDIDATE_BLOB)
    if args.verify_sources_only:
        print("Verified both exact source blobs")
        return
    if args.output.exists():
        parser.error("Choose a new output filename")
    if not Path("/proc/self/status").is_file():
        parser.error("Linux /proc is required for sampled RSS")
    if any(os.environ.get(k) != "1" for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")):
        parser.error("Set OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 before Python starts")
    with tempfile.TemporaryDirectory(prefix="synapse-streaming-", dir=args.scratch) as temporary:
        root = Path(temporary).resolve()
        base = root / "baseline/core/memory.py"
        candidate = root / "candidate/core/memory.py"
        for src, dest, expected in [(args.baseline_source, base, BASE_BLOB), (args.candidate_source, candidate, CANDIDATE_BLOB)]:
            dest.parent.mkdir(parents=True)
            dest.write_bytes(src.read_bytes())
            verify(dest, expected)
        results = {}
        for n, d, pairs in ((1000, 128, 20), (5000, 128, 20), (5000, 384, 12)):
            results[f"{n}x{d}"] = evaluate(root, base, candidate, n, d, pairs)
        peaks = peak_results(root, base, candidate)
        assert not ATTEMPTS
        data = {
            "base_blob": BASE_BLOB, "candidate_blob": CANDIDATE_BLOB,
            "python": sys.version, "numpy": np.__version__, "sqlite": sqlite3.sqlite_version,
            "method": "Alternating paired timings after 3 discarded warmups; actual search with synthetic fixtures, 6 checked limits. Separate sampled child /proc RSS (4 untraced runs) and Python tracemalloc (2 traced runs) per 5000-row variant; no provider or personal data.",
            "results": results, "peak_memory": peaks, "provider_attempts": ATTEMPTS,
        }
    with args.output.open("x") as out:
        out.write(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
