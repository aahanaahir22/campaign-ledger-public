import json
import tempfile
import unittest
from pathlib import Path

from analyze import ROOT, run, sample_size


class SearchAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.brief = json.loads((ROOT / "brief.json").read_text())
        self.write("assignments", """user_id,arm,assigned_at,market,device
a,Control,2026-10-05 00:00:00,US,Mobile
b,Treatment,2026-10-05 00:00:00,US,Mobile
c,Treatment,2026-11-01 00:00:00,US,Mobile
""")
        self.write("events", """event_id,user_id,event_type,event_at
i,a,impression,2026-10-05 00:01:00
i,a,impression,2026-10-05 00:01:00
c1,a,click,2026-10-05 00:02:00
c2,a,click,2026-10-06 00:02:00
j,b,impression,2026-10-05 00:01:00
""")
        self.write("bookings", """booking_id,user_id,booked_at,canceled_at
b1,a,2026-10-06 01:00:00,
b2,a,2026-10-06 02:00:00,
b3,a,2026-10-06 03:00:00,2026-10-07 12:00:00
b4,b,2026-10-13 01:00:00,
b5,c,2026-11-02 01:00:00,
""")
        self.write("spend", """day,arm,market,device,spend_cents
2026-10-05,Control,US,Mobile,75
2026-10-06,Control,US,Mobile,125
""")

    def write(self, table, content):
        (self.data / f"{table}.csv").write_text(content)

    def test_hand_reconciled_results(self):
        result = run(self.data, {**self.brief, "as_of": "2026-11-15"})
        self.assertEqual(result["summary"]["Control"], dict(
            assigned=1, mature=1, bookers=1, bookings=3, cancellations=1))
        self.assertEqual(result["summary"]["Treatment"], dict(
            assigned=2, mature=1, bookers=0, bookings=0, cancellations=0))
        media = {tuple(str(value) for value in row[:2]): row[4:] for row in result["media_daily"]["rows"]}
        self.assertEqual(media["2026-10-05", "Control"], (1, 1, 75, 0))
        self.assertEqual(media["2026-10-06", "Control"], (0, 1, 125, 2))
        self.assertEqual(media["2026-10-05", "Treatment"], (1, 0, None, 0))
        final = run(self.data, self.brief)
        self.assertEqual(final["summary"]["Treatment"]["bookers"], 1)
        self.assertEqual(sum(row[-1] for row in final["media_daily"]["rows"]), 2)

    def test_source_after_reporting_cutoff(self):
        result = run(self.data, {**self.brief, "as_of": "2026-10-05"})
        self.assertEqual(result["summary"]["Treatment"]["assigned"], 1)
        self.assertEqual(sum(row[6] or 0 for row in result["media_daily"]["rows"]), 75)

    def test_reject_conflicting_event(self):
        with (self.data / "events.csv").open("a") as handle:
            handle.write("i,a,click,2026-10-05 00:01:00\n")
        with self.assertRaisesRegex(ValueError, "Conflicting event"):
            run(self.data, self.brief)

    def test_reject_duplicate_spend(self):
        with (self.data / "spend.csv").open("a") as handle:
            handle.write("2026-10-06,Control,US,Mobile,125\n")
        with self.assertRaisesRegex(ValueError, "duplicate spend"):
            run(self.data, self.brief)

    def test_planned_sample(self):
        self.assertEqual(sample_size(.04, .008, .05, .8), 10317)


if __name__ == "__main__":
    unittest.main()
