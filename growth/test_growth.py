"""Independent regression checks for experiment evidence."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from ledger_growth import (
    ROOT, digest, evaluate, import_snapshot, load_protocol, make_decision,
    planned_sizes, record_review, save_json, split_check, verify_report, verify_snapshot,
)
from generate import generate
from analyze import sample_size

BRIEF = ROOT / "experiments/search-headline/brief.json"


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.protocol = load_protocol(BRIEF)

    def test_planner(self):
        p = self.protocol
        expected = sample_size(p["baseline_booking_rate"], p["minimum_detectable_lift"], p["alpha"], p["power"])
        self.assertEqual(planned_sizes(p), {"Control": expected, "Treatment": expected})
        p["treatment_share"] = .7
        targets = planned_sizes(p)
        self.assertAlmostEqual(targets["Treatment"] / targets["Control"], 7 / 3, places=3)

    def test_split(self):
        value, method = split_check(2, 2, .5)
        self.assertAlmostEqual(value, 1.)
        self.assertEqual(method, "exact binomial")
        self.assertLess(split_check(24000, 30000, .5)[0], .001)

    def test_decisions(self):
        p = self.protocol
        c = dict(assigned=24000, mature=24000, bookers=960, bookings=1000, cancellations=100)
        t = dict(assigned=24000, mature=24000, bookers=1440, bookings=1500, cancellations=150)
        def decide():
            return make_decision({"summary": {"Control": c, "Treatment": t}}, p, True)["decision"]
        self.assertEqual(decide(), "Stage rollout")
        t["cancellations"] = 450
        self.assertEqual(decide(), "Review cancellation guardrail")
        t["assigned"] = 30000
        self.assertEqual(decide(), "Investigate data quality")
        t["assigned"] = 24000
        p["as_of"] = "2026-11-02"
        self.assertEqual(decide(), "Continue collecting data")

    def test_invalid_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "protocol.json"
            save_json(p, {**self.protocol, "treatment_share": 1})
            with self.assertRaises(ValueError):
                load_protocol(p)


class EvidenceTests(unittest.TestCase):
    def test_snapshot_self_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            generate(root / "source", "rollout", 150)
            s, _ = import_snapshot(root / "source", BRIEF, root / "work")
            again, _ = import_snapshot(root / "source", BRIEF, root / "work")
            self.assertEqual(s, again)
            self.assertEqual(verify_snapshot(s)["snapshot_id"], s.name)
            with (s / "events.csv").open("a") as f:
                f.write("tampered\n")
            with self.assertRaisesRegex(ValueError, "source changed"):
                verify_snapshot(s)

    def test_review_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            w = Path(temp)
            (w / "reports").mkdir()
            def publish(revision):
                report = {"revision": revision}
                report["report_id"] = digest(report)
                save_json(w / "reports" / (report["report_id"] + ".json"), report)
                save_json(w / "current.json", {"report_id": report["report_id"]})
                return report["report_id"]
            old = publish(1)
            record_review(w, old, "analyst", "submit")
            with self.assertRaises(ValueError):
                record_review(w, old, "analyst", "approve")
            record_review(w, old, "reviewer", "approve")
            path = w / "reports" / (old + ".json")
            verify_report(path)
            save_json(path, {"revision": 99, "report_id": old})
            with self.assertRaisesRegex(ValueError, "checksum"):
                verify_report(path)
            publish(2)
            with self.assertRaisesRegex(ValueError, "stale"):
                record_review(w, old, "reviewer", "approve")

    @unittest.skipUnless(os.environ.get("LEDGER_BINARY"), "build C++ binary and set LEDGER_BINARY")
    def test_real_http_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            generate(root / "source", "rollout", 1000)
            snapshot, _ = import_snapshot(root / "source", BRIEF, root / "work")
            r = evaluate(snapshot, os.environ["LEDGER_BINARY"], root / "work")
            e = r["evidence"]
            self.assertGreater(e["accepted"], 1000)
            self.assertEqual(e["replay_accepted"], 0)
            self.assertEqual(e["replay_duplicates"], e["submitted"])
            self.assertGreater(e["reconciled_windows"], 0)
            self.assertTrue(all(w["ledger"] == w["reference"] for w in e["windows"]))
            self.assertEqual(r["decision"]["decision"], "Continue collecting data")
            verify_report(root / "work/reports" / (r["report_id"] + ".json"))


if __name__ == "__main__":
    unittest.main()
