"""Benchmark two Campaign Ledger binaries under identical input and durability settings."""

import argparse
import gzip
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from reference import calculate
from workload import generate, queries, write_ndjson

WORKLOADS = {
    "small": {"events": 20_000, "campaigns": 6, "minutes": 5000, "queries": 1200},
    "large": {"events": 250_000, "campaigns": 6, "minutes": 50_000, "queries": 2000},
}
SEED = 847
DUPLICATE_RATE = 0.08
LATE_RATE = 0.12
SYNC_BATCH = 1000


def measure(command):
    environment = {**os.environ, "CAMPAIGN_LEDGER_REPORT_RSS": "1"}
    with tempfile.TemporaryFile() as captured:
        before = time.perf_counter_ns()
        result = subprocess.run(command, stdout=captured, stderr=subprocess.PIPE,
                                text=True, env=environment, check=False)
        elapsed = time.perf_counter_ns() - before
        result.check_returncode()
        prefix = "peak_rss_kib="
        evidence = [line.removeprefix(prefix) for line in result.stderr.splitlines() if line.startswith(prefix)]
        if len(evidence) != 1:
            raise RuntimeError(f"missing CLI memory sample: {result.stderr}")
        captured.seek(0)
        rows = [json.loads(row) for row in captured]
    return rows, elapsed / 1_000_000_000, int(evidence[0])


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[math.ceil(fraction * len(ordered)) - 1]


def result_digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def profile_run(binary, root, events, request_file, requests, event_count):
    executable = [binary, "--dir", root]
    [ingest], ingest_seconds, ingest_rss = measure([*executable, "ingest", events, "--batch-size", str(SYNC_BATCH)])
    [cold], log_restart, restart_rss = measure([*executable, "stats"])
    _, _, checkpoint_creation_rss = measure([*executable, "checkpoint"])
    [warm], checkpoint_restart, checkpoint_rss = measure([*executable, "stats"])
    rows, cli_query_seconds, query_rss = measure([*executable, "query-many", request_file, "--timings"])
    assert len(rows) == len(requests)
    assert cold["replayed_events"] == ingest["accepted"] and warm["replayed_events"] == 0
    assert sum(ingest.values()) == event_count and ingest["invalid"] == ingest["conflicting"] == 0
    query_ns = [result.pop("query_ns") for result in rows]
    narrow_ns = [latency for index, latency in enumerate(query_ns) if index % 10 < 8]
    digest = result_digest(rows)
    return {
        "accepted_events": ingest["accepted"],
        "ingest_input_per_second": event_count / ingest_seconds,
        "ingest_accepted_per_second": ingest["accepted"] / ingest_seconds,
        "ingest_seconds": ingest_seconds,
        "peak_rss_kib": max(ingest_rss, restart_rss, checkpoint_creation_rss, checkpoint_rss, query_rss),
        "phase_rss_kib": {"ingest": ingest_rss, "wal_restart": restart_rss,
                          "checkpoint_write": checkpoint_creation_rss, "checkpoint_restart": checkpoint_rss,
                          "query": query_rss},
        "wal_restart_ms": log_restart * 1000,
        "checkpoint_restart_ms": checkpoint_restart * 1000,
        "query_cli_seconds": cli_query_seconds,
        "query_p50_ns": percentile(query_ns, 0.5),
        "query_p95_ns": percentile(query_ns, 0.95),
        "narrow_query_p95_ns": percentile(narrow_ns, 0.95),
        "query_samples_ns": query_ns,
        "result_sha256": digest,
    }


def platform_details():
    cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name")), "unavailable")
    return {"platform": platform.platform(), "cpu": cpu, "available_logical_cpus": len(os.sched_getaffinity(0))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("optimized", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--build-description", required=True)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("runs must be positive")
    binaries = {"baseline": args.baseline.resolve(), "optimized": args.optimized.resolve()}
    args.output.mkdir(parents=True, exist_ok=True)
    metadata = {
        **platform_details(), "build": args.build_description, "run_count": args.runs,
        "filesystem": subprocess.check_output(["findmnt", "-n", "-o", "FSTYPE,OPTIONS", "-T", args.output], text=True).strip(),
        "seed": SEED, "duplicate_rate": DUPLICATE_RATE, "late_rate_for_new_events": LATE_RATE,
        "sync_batch": SYNC_BATCH, "query_mix": "80% up to 5 minutes, 10% up to 60 minutes, 10% full horizon",
        "settings": WORKLOADS,
        "timing": "Fresh databases; warm OS cache allowed. Query samples exclude CLI startup, recovery and JSON I/O. "
                  "Restart timings include process startup and emitting stats. Ingest includes JSON parsing and sync.",
    }
    raw = {}
    summary = {}
    with tempfile.TemporaryDirectory(dir=args.output) as temporary:
        workspace = Path(temporary)
        for name, config in WORKLOADS.items():
            data = workspace / f"{name}.ndjson"
            request_file = workspace / f"{name}-queries.ndjson"
            write_ndjson(data, generate(config["events"], config["campaigns"], config["minutes"],
                                        DUPLICATE_RATE, LATE_RATE, SEED))
            requests = list(queries(config["queries"], config["campaigns"], config["minutes"], SEED))
            write_ndjson(request_file, requests)
            runs = {key: [] for key in binaries}
            for number in range(args.runs):
                order = list(binaries) if number % 2 == 0 else list(reversed(binaries))
                for variant in order:
                    database = workspace / f"{name}-{number}-{variant}"
                    runs[variant].append(profile_run(binaries[variant], database, data, request_file,
                                                     requests, config["events"]))
            expected = result_digest(calculate([data], requests, workspace))
            assert {row["result_sha256"] for results in runs.values() for row in results} == {expected}
            raw[name] = runs
            summary[name] = {
                variant: {key: statistics.median(run[key] for run in results)
                          for key, value in results[0].items() if isinstance(value, (int, float))}
                for variant, results in runs.items()
            }
    with gzip.open(args.output / "runs.json.gz", "wt", encoding="utf-8") as output:
        json.dump({"metadata": metadata, "runs": raw}, output, sort_keys=True)
    (args.output / "summary.json").write_text(json.dumps({"metadata": metadata, "median": summary}, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
