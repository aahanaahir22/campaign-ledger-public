"""Generate valid, deterministic NDJSON events and named campaign query ranges."""

import argparse
import json
import random
from pathlib import Path

MINUTE = 60_000


def generate(count, campaigns, minutes, duplicate_rate, late_rate, seed):
    rng = random.Random(seed)
    originals = []
    for row in range(count):
        if originals and rng.random() < duplicate_rate:
            yield rng.choice(originals)
            continue
        minute = row * minutes // count
        if rng.random() < late_rate and minute > 0:
            minute -= rng.randint(1, min(minute, 120))
        event = {
            "event_id": f"event-{row}",
            "campaign_id": f"campaign-{rng.randrange(campaigns)}",
            "event_type": rng.choices(["impression", "click", "conversion"], [84, 13, 3])[0],
            "event_time_ms": minute * MINUTE + rng.randrange(MINUTE),
        }
        originals.append(event)
        yield event


def queries(count, campaigns, minutes, seed):
    rng = random.Random(seed + 1)
    for index in range(count):
        start = rng.randrange(minutes)
        width = 5 if index % 10 < 8 else 60 if index % 10 == 8 else minutes
        if width == minutes:
            start = 0
        yield [f"campaign-{rng.randrange(campaigns)}", start * MINUTE, min(start + width, minutes) * MINUTE]


def write_ndjson(path, rows):
    with path.open("w", encoding="utf-8") as output:
        for row in rows:
            output.write(json.dumps(row, separators=(",", ":")) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--events", type=int, default=10_000)
    parser.add_argument("--campaigns", type=int, default=12)
    parser.add_argument("--minutes", type=int, default=7200)
    parser.add_argument("--queries", type=int, default=1000)
    parser.add_argument("--duplicate-rate", type=float, default=0.08)
    parser.add_argument("--late-rate", type=float, default=0.12)
    parser.add_argument("--seed", type=int, default=847)
    args = parser.parse_args()
    if min(args.events, args.campaigns, args.minutes, args.queries) < 1:
        parser.error("events, campaigns, minutes and queries must be positive")
    if any(not 0 <= rate <= 1 for rate in (args.duplicate_rate, args.late_rate)):
        parser.error("rates must be between zero and one")
    args.output.mkdir(parents=True, exist_ok=True)
    write_ndjson(args.output / "events.ndjson", generate(
        args.events, args.campaigns, args.minutes, args.duplicate_rate, args.late_rate, args.seed))
    write_ndjson(args.output / "queries.ndjson", queries(args.queries, args.campaigns, args.minutes, args.seed))


if __name__ == "__main__":
    main()
