"""Fictional local top-k ordering and no-stale-result checks."""
import importlib.util
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import sys
import tempfile
import types
import unittest

ROOT = Path(os.environ.get("SOURCE_ROOT", ".")).resolve()
def forbidden(*args, **kwargs):
    raise AssertionError("Provider/network access is forbidden")
sys.modules["requests"] = types.SimpleNamespace(post=forbidden)
spec = importlib.util.spec_from_file_location("synapse_memory_under_test", ROOT / "core/memory.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FictionalMemory(module.VectorMemory):
    def __init__(self, path, query):
        self.query = query
        super().__init__(path)

    def get_embedding(self, text, model="fixture"):
        return self.query


def reference(query, rows, k):
    def unit(value):
        if not isinstance(value, list) or len(value) != len(query):
            return None
        try:
            v = [float(x) for x in value]
            if not all(math.isfinite(x) for x in v):
                return None
            norm = math.sqrt(math.fsum(x*x for x in v))
            if not math.isfinite(norm) or not norm:
                return None
            return [x/norm for x in v]
        except (ValueError, TypeError, OverflowError):
            return None
    q = unit(query)
    out = []
    for ident, raw in sorted(rows):
        try:
            v = unit(json.loads(raw))
        except (ValueError, TypeError):
            continue
        if v is None:
            continue
        score = max(-1., min(1., math.fsum(a*b for a,b in zip(q,v))))
        out.append((ident, score))
    return sorted(out, key=lambda x: x[1], reverse=True)[:k]


class LocalStreamingTopK(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="fictional-streaming-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fixture.sqlite"
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, content TEXT, role TEXT)")

    def populate(self, rows, query):
        memory = FictionalMemory(self.path, query)
        with sqlite3.connect(self.path) as conn:
            conn.executemany("INSERT INTO messages VALUES (?, ?, ?)",
                             [(ident, f"Fictional {ident}", "fixture") for ident, _ in rows])
            conn.executemany("INSERT INTO embeddings VALUES (?, ?)", rows)
        return memory

    def assert_reference(self, found, expected):
        self.assertEqual([r["content"] for r in found],
                         [f"Fictional {ident}" for ident, _ in expected])
        self.assertTrue(all(r["role"] == "fixture" for r in found))
        for actual, (_, score) in zip(found, expected):
            self.assertAlmostEqual(actual["similarity"], score, places=12)

    def test_exact_cutoff_ties_keep_sql_order_for_many_limits(self):
        rows = [(f"id-{i:03}", "[1,0]") for i in range(64)]
        rows += [("a-negative", "[-1,0]"), ("b-zero", "[0,0]"),
                 ("c-wrong-shape", "[1,0,0]"), ("d-bad-json", "not json")]
        random.Random(11).shuffle(rows)
        memory = self.populate(rows, [1.,0.])
        for k in (1,3,17,63,64,65,100):
            with self.subTest(k=k):
                self.assert_reference(memory.search("fictional", k),
                                      reference([1.,0.], rows, k))

    def test_held_out_vectors_and_invalid_rows(self):
        rng = random.Random(20270411)
        dims = 17
        query = [rng.uniform(-1,1) for _ in range(dims)]
        rows = [(f"r-{i:04}", json.dumps([rng.uniform(-1,1) for _ in range(dims)]))
                for i in range(300)]
        valid = [str(x) for x in query]
        rows += [("numeric-strings",json.dumps(valid)),
                 ("boolean-vector",json.dumps([True]+[False]*(dims-1))),
                 ("bad-dimension",json.dumps([1.]*(dims+1))),
                 ("zero",json.dumps([0.]*dims)),
                 ("nan","[NaN]"), ("huge",json.dumps([1e308]*dims)),
                 ("tiny",json.dumps([1e-300]*dims)),
                 ("nested",json.dumps([[1.]]*dims)),
                 ("bad",json.dumps(["bad"]*dims)),
                 ("missing",None), ("object",'{"value":1}')]
        rng.shuffle(rows)
        memory = self.populate(rows,query)
        for k in (1,5,30,1000):
            with self.subTest(k=k):
                self.assert_reference(memory.search("fictional", k),
                                      reference(query, rows, k))

    def test_repeated_search_and_reopening_see_recent_fixture_changes(self):
        rows = [("a","[1,0]"),("b","[0,1]"),("c","[-1,0]")]
        memory = self.populate(rows,[1.,0.])
        self.assert_reference(memory.search("fictional",1),[("a",1.)])
        # Intentional updates to synthetic fixtures only.
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE embeddings SET vector=? WHERE message_id='a'",("[-1,0]",))
            conn.execute("UPDATE embeddings SET vector=? WHERE message_id='b'",("[1,0]",))
        self.assert_reference(memory.search("fictional",1),[("b",1.)])
        reopened = FictionalMemory(self.path,[1.,0.])
        self.assert_reference(reopened.search("fictional",1),[("b",1.)])
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
