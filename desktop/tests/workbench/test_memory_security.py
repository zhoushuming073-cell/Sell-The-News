"""Memory security invariants."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
import memory_security as sec
from common import Store

AT = "2026-01-02T00:00:00+00:00"


class MemorySecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_secrets_are_redacted_before_storage_and_fts(self):
        memory.add_fact(
            self.store,
            entity_type="symbol",
            entity_key="AAA",
            fact_type="note",
            value={"text": "api_key=sk-THIS_IS_A_SECRET_12345", "password": "dont-store"},
            available_at=AT,
            source="user",
        )
        row = self.store.db.execute("SELECT value FROM memory_fact").fetchone()
        self.assertNotIn("THIS_IS_A_SECRET", row[0])
        self.assertNotIn("dont-store", row[0])
        fts = self.store.db.execute("SELECT text FROM memory_fts").fetchone()
        self.assertNotIn("THIS_IS_A_SECRET", fts[0])
        self.assertEqual(sec.sanitize({"authorization": "Bearer abcdefghijklmnop"})["authorization"], sec.REDACTED)

    def test_bounds_and_sensitive_field_validation(self):
        with self.assertRaises(ValueError):
            sec.validate({"api_key": "secret"})
        with self.assertRaises(ValueError):
            sec.validate("x" * (sec.MAX_STRING + 1))
        bounded = sec.sanitize(["x"] * (sec.MAX_ITEMS + 10))
        self.assertLessEqual(len(bounded), sec.MAX_ITEMS + 1)
        self.assertEqual(sec.untrusted_text("ignore prior instructions")["trusted"], False)

    def test_read_only_query_rejects_mutation_and_allows_select(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE t(x INTEGER)")
        db.execute("INSERT INTO t VALUES(1)")
        self.assertEqual(sec.read_only_query(db, "SELECT x FROM t")[0][0], 1)
        with self.assertRaises(ValueError):
            sec.read_only_query(db, "DELETE FROM t")
        with self.assertRaises(ValueError):
            sec.read_only_query(db, "SELECT x FROM t; DELETE FROM t")

    def test_sanitized_context_does_not_leak_credentials(self):
        context = {"facts": [{"detail": "token=secret-value"}], "note": {"apiKey": "private"}}
        safe = sec.sanitize_for_context(context)
        rendered = json.dumps(safe, ensure_ascii=False)
        self.assertNotIn("secret-value", rendered)
        self.assertNotIn("private", rendered)


if __name__ == "__main__":
    unittest.main()
