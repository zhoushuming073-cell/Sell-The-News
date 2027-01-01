"""Adversarial event fixtures. No local model or external connection required."""

import sys, unittest, contextlib
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import events, wire, triage


class Issuer(unittest.TestCase):
    def setUp(self):
        self.n = dict(
            title="Example Holdings court decision",
            published="2026-01-01T00:00:00+00:00",
            url="https://example.org/news",
            via="Alpaca",
            id="a",
            symbols=["XYZ", "DEF"],
        )
        self.e = Mock()
        self.e.cached.return_value = (
            0,
            {
                "XYZ": {"title": "Example Holdings Inc."},
                "DEF": {"title": "Counterparty Inc."},
            },
        )
        self.e.inference_lock.return_value = contextlib.nullcontext()
        self.e.MODEL = "local"
        self.e.generate.return_value = dict(pick=1, role="诉讼当事人", state="已确认")
        self.body = "The court ruled in favor of Example Holdings."
        self.votes = {
            "XYZ": {"direction": "利好", "reason": "法院判决有利于该公司"},
            "DEF": {"direction": "利空", "reason": "相对方"},
        }

    def test_no_spillover(self):
        v = events.assess(self.e, self.n, self.body, self.votes)
        self.assertEqual(v["perEntity"]["XYZ"]["direction"], 1)
        self.assertEqual(v["perEntity"]["XYZ"]["evidence"], self.body)
        self.assertIsNone(v["perEntity"]["DEF"]["direction"])
        self.assertIsNone(v["direction"])

    def test_no_role_reversal(self):
        self.votes["XYZ"]["direction"] = "利空"
        v = events.assess(self.e, self.n, self.body, self.votes)
        events.reconcile(self.n, self.votes, v)
        self.assertIsNone(v["perEntity"]["XYZ"]["direction"])
        self.assertEqual(self.votes["XYZ"]["direction"], "证据不足")
        self.assertEqual(v["perEntity"]["XYZ"]["fullVote"], "利空")

    def test_conditional_or_bad_index(self):
        for bad in [False, True, 0, -1, 42]:
            self.e.generate.return_value["pick"] = bad
            self.assertIsNone(
                events.assess(self.e, self.n, self.body, self.votes)["perEntity"][
                    "XYZ"
                ]["direction"]
            )
        self.e.generate.return_value["pick"] = 1
        self.n["title"] = "Example reportedly won the lawsuit"
        self.assertIsNone(
            events.assess(self.e, self.n, self.body, self.votes)["perEntity"]["XYZ"][
                "direction"
            ]
        )

    def test_buyer_never_wins_order(self):
        self.e.generate.return_value.update(role="买方")
        x = events.assess(
            self.e,
            self.n,
            "Example Holdings awarded a contract to its supplier.",
            self.votes,
        )
        self.assertIsNone(x["perEntity"]["XYZ"]["direction"])

    def test_late_evidence(self):
        x = events.assess(
            self.e,
            self.n,
            "A background paragraph without relevant news. " * 130 + self.body,
            self.votes,
        )
        self.assertEqual(x["perEntity"]["XYZ"]["direction"], 1)

    def test_actual_installation(self):
        self.e.generate.return_value.update(role="供方")
        self.n.update(title="Example installs a system", providerText="saved")
        x = events.assess(
            self.e,
            self.n,
            "Example reported installation and customer acceptance of a new machine.",
            self.votes,
        )
        self.assertEqual(x["perEntity"]["XYZ"]["direction"], 1)
        self.assertEqual(triage.classify(self.n, ["XYZ"])[0], "P1")

    def test_constrained_mode_expires(self):
        self.e.cached.return_value = (100, True)
        self.assertTrue(triage.constrained(self.e, 101))
        self.assertFalse(triage.constrained(self.e, 700))
        self.assertFalse(triage.constrained(self.e, 90))
        self.assertEqual(triage.compact_request(["headline"])["keep_alive"], "8s")

    def test_sec_cik_mismatch(self):
        response = Mock(status_code=200, headers={})
        response.json.return_value = {"cik": 99}
        with (
            patch.object(wire, "fetch", return_value=response),
            self.assertRaises(wire.Offline),
        ):
            wire.step(
                self.e,
                "Shares:XYZ",
                {},
                wire.DEFAULT,
                ["XYZ"],
                {"XYZ": {"cik_str": 98}},
            )
        self.e.store.assert_not_called()
