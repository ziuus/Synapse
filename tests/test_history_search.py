"""Actual local CLI and SQLite tests on entirely fictional disposable histories."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]


class HistorySearch(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synapse-history-fixture-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.db = self.home / "data" / "synapse.db"
        self.env = {key: value for key, value in os.environ.items()
                    if key in ("PATH", "SYSTEMROOT", "WINDIR", "LC_ALL")}
        self.env.update(HOME=str(self.home), TMPDIR=str(self.home), TEMP=str(self.home),
                        PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        # Use the actual canonical DB module in the disposable cwd; no real profile.
        code = """
import json
from interfaces import db
a = db.create_session("Fictional A")
b = db.create_session("Fictional B")
db.add_message(a, "user", "Fictional orchard %_ café")
db.add_message(a, "assistant", "Fictional orchard second")
db.add_message(b, "user", "Fictional orchard other")
print(json.dumps([a,b]))
"""
        self.a, self.b = json.loads(self.run_python("-c", code).stdout)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            rows = conn.execute("SELECT id, content FROM messages").fetchall()
            self.ids = {content: id for id, content in rows}
            conn.execute("UPDATE messages SET created_at = ?", ("2026-12-24 10:30:00.000001",))
            conn.execute("UPDATE messages SET created_at = ? WHERE session_id = ?",
                         ("2026-12-25 01:00:00", self.b))
        self.log_dir_existed = (ROOT / "logs").exists()

    def run_python(self, *args, stdin=None):
        return subprocess.run([sys.executable, *args], cwd=self.home, env=self.env,
                              input=stdin, capture_output=True, text=True, timeout=10)

    def search(self, *args, stdin=None):
        return self.run_python(str(ROOT / "main.py"), *args, stdin=stdin)

    def results(self, *args, stdin=None):
        result = self.search(*args, stdin=stdin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def ids_for(self, *args):
        return [item["id"] for item in self.results(*args)]

    def test_session_scope_tied_timestamps_and_stable_pages(self):
        common = ["--search-history", "orchard", "--session-id", self.a]
        expected = sorted([self.ids["Fictional orchard %_ café"], self.ids["Fictional orchard second"]])
        self.assertEqual(self.ids_for(*common), expected)
        self.assertEqual(self.ids_for(*common, "--history-limit", "1") +
                         self.ids_for(*common, "--history-limit", "1", "--history-offset", "1"), expected)
        self.assertEqual(self.results(*common, "--history-offset", "2"), [])

    def test_explicit_all_scope_literal_and_role(self):
        common = ["--search-history", "orchard", "--all-sessions"]
        results = self.results(*common)
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0]["session_id"], self.b)
        self.assertEqual(len(self.results(*common, "--history-role", "user")), 2)
        self.assertEqual(self.results(*common, "--history-role", "USER"), [])
        self.assertEqual(len(self.results("--search-history", "%_", "--all-sessions")), 1)
        self.assertEqual(self.results("--search-history", "Orchard", "--all-sessions"), [])
        self.assertEqual(len(self.results("--search-history", "café", "--all-sessions")), 1)

    def test_calendar_dates_are_inclusive_and_naive(self):
        common = ["--search-history", "orchard", "--all-sessions"]
        self.assertEqual(len(self.results(*common, "--from-date", "2026-12-24",
                                         "--to-date", "2026-12-24")), 2)
        match = self.results(*common, "--from-date", "2026-12-25",
                             "--to-date", "2026-12-25")
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["created_at"], "2026-12-25 01:00:00")

    def test_validation_missing_db_and_no_implicit_model_mode(self):
        common = ["--search-history", "orchard", "--all-sessions"]
        invalid = [
            ["--search-history", "orchard"],
            [*common, "--session-id", self.a],
            ["--search-history", "orchard", "--session-id", "fictional-missing"],
            [*common, "--from-date", "2026-02-30"],
            [*common, "--to-date", "20261224"],
            [*common, "--from-date", "2026-12-25", "--to-date", "2026-12-24"],
            [*common, "--history-limit", "0"],
            [*common, "--history-limit", "101"],
            [*common, "--history-offset", "-1"],
            ["--search-history", "x"*257, "--all-sessions"],
            ["--search-history", " ", "--all-sessions"],
            [*common, "--serve"],
            ["--history-limit", "1"],
            [*common, "--history-db", str(self.home / "never-created.db")],
        ]
        for args in invalid:
            with self.subTest(args=args[:2]):
                result = self.search(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("ollama", result.stdout.lower())
        self.assertFalse((self.home / "never-created.db").exists())

    def test_actual_add_update_delete_and_reopen(self):
        common = ["--search-history", "orchard", "--all-sessions"]
        code = """
from interfaces import db
db.add_message(%r, "user", "Fictional orchard next")
""" % self.b
        self.assertEqual(self.run_python("-c", code).returncode, 0)
        self.assertEqual(len(self.results(*common)), 4)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE messages SET content = 'changed fictional text' WHERE id = ?",
                         (self.ids["Fictional orchard second"],))
        self.assertEqual(len(self.results(*common)), 3)
        self.assertEqual(self.run_python("-c",
                         "from interfaces import db; db.delete_session(%r)" % self.b).returncode, 0)
        self.assertEqual(self.ids_for(*common), [self.ids["Fictional orchard %_ café"]])

    def test_read_only_legacy_schema_without_latencies_or_session_roles(self):
        old = self.home / "legacy history #1.db"
        with closing(sqlite3.connect(old)) as conn, conn:
            conn.executescript("""
                CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT);
                CREATE TABLE messages(id TEXT PRIMARY KEY, session_id TEXT, role TEXT,
                                      content TEXT, model TEXT, created_at TIMESTAMP);
                INSERT INTO sessions VALUES ('old', 'Fictional legacy');
                INSERT INTO messages VALUES ('old-id','old','user','legacy orchard',NULL,'2020-02-29 09:10:00');
                INSERT INTO messages VALUES ('orphan','deleted','user','legacy orchard',NULL,'2021-01-01 09:10:00');
            """)
        before = old.read_bytes()
        self.assertEqual(self.ids_for("--search-history", "orchard", "--all-sessions",
                                      "--history-db", str(old)), ["old-id"])
        self.assertEqual(old.read_bytes(), before)
        with closing(sqlite3.connect(old)) as conn:
            self.assertNotIn("latency", [row[1] for row in conn.execute("PRAGMA table_info(messages)")])

    def test_read_only_bytes_no_log_and_bounded_stdin_excerpt(self):
        phrase = "Z"*256
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO messages (id,session_id,role,content,created_at) VALUES (?,?,?,?,?)",
                         ("fictional-long", self.a, "user", "a"*4000 + phrase + "b"*4000,
                          "2026-12-25 09:00:00"))
        before = self.db.read_bytes()
        rows = self.results("--search-history", "-", "--session-id", self.a, stdin=phrase+"\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "fictional-long")
        self.assertIn(phrase, rows[0]["excerpt"])
        self.assertLessEqual(len(rows[0]["excerpt"]), 320)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual((ROOT / "logs").exists(), self.log_dir_existed)
        self.assertFalse((self.home / "logs").exists())


if __name__ == "__main__":
    unittest.main()
