"""Crash, retry, recover, and compare the CLI results with independent SQL."""

import argparse
import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path

from reference import calculate
from workload import generate, write_ndjson


def invoke(binary, directory, *args, crash=None):
    env = os.environ.copy()
    env.pop("CAMPAIGN_LEDGER_TEST_CRASH", None)
    if crash:
        env["CAMPAIGN_LEDGER_TEST_CRASH"] = crash
    result = subprocess.run([binary, "--dir", directory, *map(str, args)],
                            capture_output=True, text=True, env=env, timeout=30)
    if crash:
        assert result.returncode == -signal.SIGKILL and not result.stdout, result
        print(f"Injected {crash}: process killed before reporting success")
        return None
    assert result.returncode == 0, result
    return [json.loads(line) for line in result.stdout.splitlines()]


def demonstrate(binary, output):
    output.mkdir(exist_ok=True)
    db = output / "ledger"
    if db.exists():
        raise ValueError("use a fresh demo directory")
    initial = output / "initial.ndjson"
    uncertain = output / "uncertain.ndjson"
    combined = list(generate(3000, 5, 360, 0.08, 0.12, 847))
    write_ndjson(initial, combined[:1500])
    write_ndjson(uncertain, combined[1500:])
    with uncertain.open("ab") as stream:
        stream.write(b"invalid json\n")
        conflict = {**combined[0], "campaign_id": "conflicting-campaign"}
        stream.write((json.dumps(conflict) + "\n").encode())

    [first] = invoke(binary, db, "ingest", initial)
    print(f"Acknowledged initial ingest: {first['accepted']} unique events")
    invoke(binary, db, "checkpoint")
    invoke(binary, db, "ingest", uncertain, "--batch-size", 20, crash="after-log-sync")
    [survived] = invoke(binary, db, "stats")
    assert survived["unique_events"] == first["accepted"] + 20, survived
    [retry] = invoke(binary, db, "ingest", uncertain, "--batch-size", 20)
    assert retry["duplicate"] >= 20 and retry["invalid"] == 1 and retry["conflicting"] == 1, retry
    print(f"Retry: {retry['accepted']} newly accepted, {retry['duplicate']} duplicates")

    # A process crash can leave written bytes visible in the OS cache before a sync.
    # Finishing the retry with only duplicates must still reach the sync boundary.
    one = output / "presync.ndjson"
    write_ndjson(one, [{"event_id": "presync", "campaign_id": "campaign-0",
                        "event_type": "conversion", "event_time_ms": 12}])
    invoke(binary, db, "ingest", one, "--batch-size", 1, crash="before-log-sync")
    invoke(binary, db, "ingest", one, "--batch-size", 1, crash="after-log-sync")
    [duplicate_only] = invoke(binary, db, "ingest", one, "--batch-size", 1)
    assert duplicate_only == {"accepted": 0, "duplicate": 1, "conflicting": 0, "invalid": 0}
    print("Duplicate-only retry reached the sync boundary and preserved one event")

    windows = [(0, 60), (60, 180), (180, 360), (0, 360)]
    requests = [[f"campaign-{index}", start * 60_000, end * 60_000]
                for index in range(5) for start, end in windows]
    requests.append(["missing", 0, 60_000])
    request_file = output / "queries.ndjson"
    write_ndjson(request_file, requests)
    expected = calculate([initial, uncertain, uncertain, one, one], requests, output)
    for point in ("checkpoint-before-rename", "checkpoint-after-rename"):
        invoke(binary, db, "checkpoint", crash=point)
        assert invoke(binary, db, "query-many", request_file) == expected
    invoke(binary, db, "checkpoint")
    [stats] = invoke(binary, db, "stats")
    assert stats["replayed_events"] == 0, stats
    actual = invoke(binary, db, "query-many", request_file)
    assert actual == expected, (actual, expected)
    print(f"DuckDB agreement: {len(actual)}/{len(expected)} campaign windows, all counts and CTR")
    print(f"Final checkpoint: {stats['unique_events']} unique events, {stats['buckets']} buckets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        demonstrate(args.binary.resolve(), args.output)
    else:
        with tempfile.TemporaryDirectory() as temporary:
            demonstrate(args.binary.resolve(), Path(temporary))


if __name__ == "__main__":
    main()
