"""Offline history excerpts must preserve exact Unicode text across stored NULs."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
QUERY = "history-marker"
TEXTS = [
    "ordinary café before " + QUERY + " after",
    "prefix\0" + QUERY + " after",
    "☕e\u0301 🪴 " + "z" * 80 + "\0" + "y" * 66 + QUERY + " trailing",
    "prefix \x1b[31m" + QUERY + "\0remaining \x1b[0mfictional output",
    "some\0" + "q" * 10 + QUERY + "\0" + "👀" * 400,
    "another without a matching literal",
]


class HistoryExcerptIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="synapse-excerpt-integrity-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = {key: value for key, value in os.environ.items()
                    if key in ("PATH", "SYSTEMROOT", "WINDIR", "LC_ALL")}
        self.env.update(HOME=str(self.home), TMPDIR=str(self.home), TEMP=str(self.home),
                        PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        self.db = self.home / "data" / "synapse.db"
        # The real local writer, with a clean disposable cwd/HOME; no models or API.
        source = """
import json
import sys
from interfaces import db
session = db.create_session("Fictional excerpt integrity")
for text in json.load(sys.stdin):
    db.add_message(session, "user", text)
print(session)
"""
        self.max_query = "🪴é" * 128
        self.max_text = "d" * 90 + "\0" + "☕e\u0301" * 21 + self.max_query + "\0" + "a" * 500
        seeded = self.python("-c", source, stdin=json.dumps(TEXTS + [self.max_text]))
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        self.session = seeded.stdout.strip()
        with sqlite3.connect(self.db) as conn:
            self.rows = dict(conn.execute("SELECT id, content FROM messages").fetchall())
        self.before = self.db.read_bytes()
        self.entries = sorted(p.name for p in self.db.parent.iterdir())

    def python(self, *args, stdin=None):
        return subprocess.run([sys.executable, "-B", *args], cwd=self.home, env=self.env,
                              input=stdin, capture_output=True, text=True, timeout=10)

    def search(self, query, *, stdin=None):
        result = self.python(str(ROOT / "main.py"), "--search-history", query,
                             "--session-id", self.session, stdin=stdin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        # JSON escapes embedded terminal controls, preserving their values
        # when parsed without writing raw escape sequences to stdout.
        self.assertNotIn("\0", result.stdout)
        self.assertNotIn("\x1b", result.stdout)
        self.assertEqual(self.db.read_bytes(), self.before)
        self.assertEqual(sorted(p.name for p in self.db.parent.iterdir()), self.entries)
        return {row["id"]: row["excerpt"] for row in json.loads(result.stdout)}

    def test_saved_control_characters_do_not_hide_matching_terms_or_context(self):
        found = self.search(QUERY)
        expected = {}
        for identifier, text in self.rows.items():
            if QUERY in text:
                start = max(0, text.index(QUERY) - 32)
                expected[identifier] = text[start:start + 320]
        self.assertEqual(found, expected)
        for excerpt in found.values():
            self.assertIn(QUERY, excerpt)
            self.assertLessEqual(len(excerpt), 320)
        self.assertTrue(any("\0" in excerpt for excerpt in found.values()))

    def test_maximum_unicode_term_is_preserved_in_stdout_json(self):
        found = self.search("-", stdin=self.max_query + "\n")
        self.assertEqual(len(found), 1)
        start = max(0, self.max_text.index(self.max_query) - 32)
        excerpt = next(iter(found.values()))
        self.assertEqual(excerpt, self.max_text[start:start + 320])
        self.assertIn(self.max_query, excerpt)
        self.assertEqual(len(excerpt), 320)

    def test_invalid_nul_query_is_rejected_without_echo_or_write(self):
        result = self.python(str(ROOT / "main.py"), "--search-history", "-", "--session-id", self.session,
                             stdin="fiction\0unaccepted\n")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("unaccepted", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.db.read_bytes(), self.before)
        self.assertEqual(sorted(p.name for p in self.db.parent.iterdir()), self.entries)


if __name__ == "__main__":
    unittest.main()
