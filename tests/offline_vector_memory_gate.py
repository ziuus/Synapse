import importlib.util
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import sys
import types
import unittest
import warnings

ROOT=Path(os.environ.get("SOURCE_ROOT",".")).resolve()
def forbidden(*args,**kwargs):
    raise AssertionError("No provider/network access is allowed")

# requests is absent in this runtime and must not be used for this offline test.
sys.modules["requests"] = types.SimpleNamespace(post=forbidden)
spec=importlib.util.spec_from_file_location("synapse_memory_under_test",ROOT/"core/memory.py")
memory=importlib.util.module_from_spec(spec)
spec.loader.exec_module(memory)

class OfflineMemory(memory.VectorMemory):
    def __init__(self,path,embedding):
        self.embedding=embedding
        self.calls=0
        super().__init__(path)
    def get_embedding(self,text,model="fictional-fixture"):
        self.calls+=1
        return self.embedding

class VectorMemoryRegression(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path.cwd(),prefix="fictional-memory-")
        self.path=Path(self.tmp.name)/"synthetic.sqlite"
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, content TEXT, role TEXT)")
            conn.executemany("INSERT INTO messages VALUES (?, ?, ?)",[(str(i),f"Fictional note {i}","user") for i in range(1,12)])
        self.mem=OfflineMemory(self.path,[1.0,0.0])
        self.raw("1","[1,0]")
        self.raw("2","[0,1]")
        self.raw("3","[-1,0]")
    def tearDown(self):
        self.tmp.cleanup()
    def raw(self,id,vector):
        with sqlite3.connect(self.path) as conn:
            conn.execute("INSERT OR REPLACE INTO embeddings VALUES (?,?)",(id,vector))
    def vector(self,id):
        with sqlite3.connect(self.path) as conn:
            return conn.execute("SELECT vector FROM embeddings WHERE message_id=?",(id,)).fetchone()[0]
    def names(self,results):
        return [row["content"] for row in results]
    def test_valid_cosine_rankings_and_limit(self):
        rows=self.mem.search("fixture",2)
        self.assertEqual(self.names(rows),["Fictional note 1","Fictional note 2"])
        self.assertEqual([float(x["similarity"]) for x in rows],[1.0,0.0])
    def test_malformed_json_row_does_not_destroy_valid_results(self):
        self.raw("4","not JSON")
        self.assertEqual(self.names(self.mem.search("fixture")),["Fictional note 1","Fictional note 2","Fictional note 3"])
    def test_different_embedding_dimensions_are_skipped(self):
        self.raw("4","[1,0,0]")
        self.assertEqual(self.names(self.mem.search("fixture")),["Fictional note 1","Fictional note 2","Fictional note 3"])
    def test_nonfinite_zero_and_nested_vectors_do_not_enter_results(self):
        self.raw("4","[NaN,0]")
        self.raw("5","[0,0]")
        self.raw("6","[[1,0]]")
        self.raw("7","[Infinity,0]")
        self.raw("8",'["not numeric",1]')
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",RuntimeWarning)
            rows=self.mem.search("fixture",12)
        self.assertEqual(self.names(rows),["Fictional note 1","Fictional note 2","Fictional note 3"])
        self.assertTrue(all(math.isfinite(x["similarity"]) for x in rows))
    def test_zero_query_returns_empty_instead_of_nan_results(self):
        self.mem.embedding=[0,0]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",RuntimeWarning)
            self.assertEqual(self.mem.search("fixture"),[])
    def test_invalid_limits_do_not_call_embedding_or_expose_history(self):
        for limit in (0,-1,True,2.0):
            old=self.mem.calls
            self.assertEqual(self.mem.search("fixture",limit),[])
            self.assertEqual(self.mem.calls,old)
    def test_valid_store_roundtrip_and_reopen(self):
        self.mem.embedding=[3,4]
        self.mem.store("4","Fictional note 4")
        self.assertEqual(json.loads(self.vector("4")),[3,4])
        reopened=OfflineMemory(self.path,[3,4])
        self.assertEqual(reopened.search("fixture",1)[0]["content"],"Fictional note 4")
    def test_invalid_store_does_not_replace_existing_valid_vector(self):
        original=self.vector("1")
        for bad in ([0,0],[float("nan"),1],[float("inf"),1],[[1,0]]):
            self.mem.embedding=bad
            self.mem.store("1","Fictional note 1")
            self.assertEqual(self.vector("1"),original)
    def test_result_ties_are_deterministic(self):
        self.raw("9","[1,0]")
        self.raw("4","[1,0]")
        self.assertEqual(self.names(self.mem.search("fixture",3)),["Fictional note 1","Fictional note 4","Fictional note 9"])
    def test_search_preserves_sqlite_integrity_and_rows(self):
        self.raw("4","[0,0]")
        with sqlite3.connect(self.path) as conn: before=conn.execute("SELECT * FROM embeddings ORDER BY message_id").fetchall()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",RuntimeWarning)
            self.mem.search("fixture")
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(conn.execute("SELECT * FROM embeddings ORDER BY message_id").fetchall(),before)

if __name__=="__main__":unittest.main(verbosity=2)
