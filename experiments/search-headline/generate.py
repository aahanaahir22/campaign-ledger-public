"""Build reproducible search campaign CSVs with stable assignment by user."""
import argparse
import csv
import gzip
import hashlib
import json
import random
from collections import defaultdict
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BRIEF = json.loads((ROOT / "brief.json").read_text())
SCENARIOS = {
    "rollout": (0.50, 0.17, 0.34),
    "inconclusive": (0.50, 0.17, 0.25),
    "imbalance": (0.58, 0.17, 0.34),
}
HEADERS = {
    "assignments": "user_id arm assigned_at market device",
    "events": "event_id user_id event_type event_at",
    "bookings": "booking_id user_id booked_at canceled_at",
    "spend": "day arm market device spend_cents",
}


def stable_bucket(user_id):
    digest = hashlib.sha256(user_id.encode()).digest()
    return int.from_bytes(digest[:8], "big") / (1 << 64)


def generate(output, name, users=48000):
    share, treatment_ctr, treatment_booking = SCENARIOS[name]
    start = date.fromisoformat(BRIEF["start"])
    days = (date.fromisoformat(BRIEF["end"]) - start).days + 1
    costs = {"US": 138, "UK": 117, "AU": 105}
    spend = defaultdict(int)
    output.mkdir(parents=True, exist_ok=True)

    with ExitStack() as stack:
        tables = {}
        for table, columns in HEADERS.items():
            handle = stack.enter_context(
                gzip.open(output / f"{table}.csv.gz", "wt", newline="")
            )
            tables[table] = csv.writer(handle, lineterminator="\n")
            tables[table].writerow(columns.split())

        for i in range(users):
            rng = random.Random(78146 + i)
            user = f"search-{i:06d}"
            arm = "Treatment" if stable_bucket(user) < share else "Control"
            day = start + timedelta(days=rng.randrange(days))
            assigned = datetime.combine(day, time()) + timedelta(minutes=rng.randrange(960))
            market = rng.choices(list(costs), (5, 3, 2))[0]
            device = rng.choices(("Mobile", "Desktop"), (7, 3))[0]
            segment = (arm, market, device)
            spend[day, *segment] += 0
            tables["assignments"].writerow((user, arm, assigned, market, device))
            click_at = None
            for visit in range(1 + (rng.random() < 0.22)):
                seen = assigned + timedelta(minutes=visit * 120 + 1)
                impression = (f"i-{i}-{visit}", user, "impression", seen)
                tables["events"].writerow(impression)
                if i % 397 == 0:
                    tables["events"].writerow(impression)

                base_ctr = treatment_ctr if arm == "Treatment" else 0.137
                multiplier = (1.07 if device == "Desktop" else 1) * (0.93 if market == "AU" else 1)
                if rng.random() < base_ctr * multiplier:
                    click_at = seen + timedelta(minutes=1)
                    tables["events"].writerow((f"c-{i}-{visit}", user, "click", click_at))
                    spend[click_at.date(), *segment] += round(costs[market] * rng.uniform(0.65, 1.4))

            probability = treatment_booking if arm == "Treatment" else 0.31
            if click_at is None or rng.random() >= probability:
                continue
            booked = click_at + timedelta(hours=rng.randint(1, 7 * 24 + 6))
            for order in range(1 + (rng.random() < 0.06)):
                order_at = booked + timedelta(hours=order * 2)
                canceled = order_at + timedelta(hours=rng.randint(2, 18 * 24))
                tables["bookings"].writerow(
                    (f"b-{i}-{order}", user, order_at, canceled if rng.random() < 0.15 else "")
                )

        for (day, arm, market, device), cents in sorted(spend.items()):
            tables["spend"].writerow((day, arm, market, device, cents))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--users", type=int, default=48000)
    args = parser.parse_args()
    if args.users <= 0:
        parser.error("--users must be positive")
    for scenario in SCENARIOS:
        generate(args.output / scenario, scenario, args.users)
