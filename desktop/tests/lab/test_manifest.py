import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
import store


class RunManifest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        store.init(self.db)
        self.strategy = next(
            s for s in store.listing(self.db, "strategy") if s["name"] == "双均线交叉"
        )

    def tearDown(self):
        self.db.close()

    def test_manifest_captures_snapshot_and_data_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "daily.parquet"
            path.write_bytes(b"fixture")
            job = store.prepare(
                self.db,
                dict(id=self.strategy["id"], version=1, config={}),
                "queued-fingerprint",
                {"raw": [str(path)], "calendar": [str(path)]},
            )
            manifest = store.handle(self.db, "manifest", {"id": job["id"]})

        self.assertEqual(manifest["schema"], "stn.run-manifest/v1")
        self.assertEqual(manifest["data"]["fingerprint"], "queued-fingerprint")
        self.assertEqual(manifest["data"]["groups"]["raw"]["count"], 1)
        self.assertEqual(manifest["strategy"]["files"][0]["path"], "main.py")
        self.assertEqual(manifest["config"]["start"], job["config"]["start"])

    def test_finish_updates_observed_fingerprint_in_manifest(self):
        job = store.prepare(
            self.db,
            dict(id=self.strategy["id"], version=1, config={}),
            "queued-fingerprint",
        )
        store.handle(
            self.db,
            "finish",
            {
                "id": job["id"],
                "status": "完成",
                "result": {
                    "metrics": {"total": 0.1},
                    "version": "TEST",
                    "fingerprint": "observed-fingerprint",
                    "audit": {"sessions": 2},
                },
            },
        )
        manifest = store.handle(self.db, "manifest", {"id": job["id"]})
        self.assertEqual(manifest["data"]["fingerprint"], "observed-fingerprint")
        self.assertEqual(manifest["result"]["audit"]["sessions"], 2)


if __name__ == "__main__":
    unittest.main()
