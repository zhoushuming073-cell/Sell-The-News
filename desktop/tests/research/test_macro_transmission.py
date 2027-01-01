"""Transmission evidence must use unambiguous units and available vintages."""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import macro_archive as archive
import macro_environment as environment
import macro_transmission as tx

CUT = "2026-12-31"
END = "9999-12-31"


def panel(raw=None, cut=CUT):
    view = environment.Evidence(raw or {}, cut)
    rows = tx.axes(view, environment.axis)
    json.dumps(rows, allow_nan=False)
    return {a["key"]: a for a in rows}


def epu(**kwargs):
    daily = {}
    for i in range(371):
        day = economy.day(CUT, -i)
        if kwargs.get("skip") == i:
            continue
        value = kwargs.get("now", 100) if i < 7 else kwargs.get("history", 100)
        daily[day] = (value, day)
    return daily


class TransmissionTests(unittest.TestCase):
    def test_registry(self):
        flat = tx.DAILY + tx.RECENT_WEEKLY + tx.MONTHLY + tx.QUARTERLY
        self.assertEqual(len(flat), len(tx.CAT))
        self.assertEqual(set(flat), set(tx.CAT))
        self.assertEqual({meta[0] for meta in tx.CAT.values()}, {9, 10})
        for code, meta in tx.CAT.items():
            self.assertEqual(economy.CAT[code], meta)
            self.assertEqual(archive.CODES.count(code), 1)
        for code, days in tx.FRESHNESS.items():
            self.assertEqual(environment.freshness(code), days)

    def test_empty_no_zero_vote(self):
        out = panel()
        self.assertEqual(set(out), {"global", "policyRisk", "positioning"})
        for row in out.values():
            self.assertEqual(row["covered"], 0)
            self.assertTrue(all(f["value"] is None for f in row["facts"]))

    def test_calendar_weeks_nonoverlapping_and_ties(self):
        for n, rank, label in [(100, 50, "居中"), (99, 0, "偏低"), (101, 100, "偏高")]:
            row = panel({"USEPUINDXD": epu(now=n)})["policyRisk"]
            avg, pct = row["facts"][:2]
            self.assertEqual(avg["value"], n)
            self.assertEqual(avg["base"], economy.day(CUT, -6))
            self.assertEqual(pct["value"], rank)
            self.assertEqual(pct["base"], economy.day(CUT, -370))
            self.assertTrue(row["label"].endswith(label))

    def test_policy_rank_uses_all_weekly_references(self):
        values = epu(now=4, history=5)
        for d in range(7, 14):
            mark = economy.day(CUT, -d)
            values[mark] = (1, mark)
        row = panel({"USEPUINDXD": values})["policyRisk"]
        self.assertAlmostEqual(row["facts"][1]["value"], 100 / 52, places=5)
        for missing in (1, 6, 7, 369, 370):
            row = panel({"USEPUINDXD": epu(skip=missing)})["policyRisk"]
            self.assertIsNone(row["facts"][1]["value"])
            self.assertEqual(row["label"], "政策周样本不足")
            if missing >= 7:
                self.assertEqual(row["facts"][0]["value"], 100)
            else:
                self.assertIsNone(row["facts"][0]["value"])

    def test_late_revision_of_base_controls_vintage(self):
        raw = {"EPUTRADE": {
            "2026-07-01": (150, "2026-12-30"),
            "2026-10-01": (100, "2026-11-30"),
        }}
        diff = panel(raw)["policyRisk"]["facts"][4]
        self.assertEqual(diff["vintage"], "2026-12-30")
        self.assertEqual(diff["value"], -50)
        self.assertEqual(diff["unit"], "点")

    def test_quarterly_ledger_and_survey_are_distinct(self):
        raw = {
            "EXHE2C1Q8NP": {"2026-10-01": (-15, "2026-12-17")},
            "BOGZ1FL663067003Q": {
                "2026-04-01": (100000, "2026-09-01"),
                "2026-07-01": (110000, "2026-12-11"),
            },
        }
        row = panel(raw)["positioning"]
        self.assertIn("降杠杆", row["label"])
        survey, _, total, delta = row["facts"]
        self.assertEqual((survey["value"], survey["unit"]), (-15, "%"))
        self.assertEqual((total["value"], total["unit"]), (110, "十亿美元"))
        self.assertEqual(delta["value"], 10)
        del raw["EXHE2C1Q8NP"]
        self.assertEqual(panel(raw)["positioning"]["label"], "杠杆调查待补")

    def test_inclusive_survey_vintage_and_withdrawal(self):
        data = dict(
            since="2005-01-01",
            through=CUT,
            rows=[
                ["2026-10-01", "2026-12-17", "2026-12-19", -15],
                ["2026-10-01", "2026-12-20", "2026-12-25", 0],
                ["2026-10-01", "2026-12-26", END, None],
                ["2027-01-01", "2026-12-30", END, 99],
            ],
        )
        for cut, expected in (
            ("2026-12-16", None), ("2026-12-17", -15), ("2026-12-19", -15),
            ("2026-12-20", 0), ("2026-12-25", 0), ("2026-12-26", None), (CUT, None),
        ):
            raw = {"EXHE2C1Q8NP": archive.visible(data, cut)}
            self.assertEqual(panel(raw, cut)["positioning"]["facts"][0]["value"], expected)

    def test_delayed_monthly_observation_expires(self):
        start = dt.date(2026, 10, 1)
        raw = {"IGREA": {str(start): (-7, "2026-12-10")}}
        valid = panel(raw, str(start + dt.timedelta(days=120)))["global"]
        self.assertIn("低于趋势", valid["label"])
        stale = panel(raw, str(start + dt.timedelta(days=121)))["global"]
        self.assertEqual(stale["facts"][0]["status"], "过期")
        self.assertIsNone(stale["facts"][0]["value"])


if __name__ == "__main__":
    unittest.main()
