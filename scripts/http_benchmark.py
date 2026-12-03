"""Reproduce the mixed HTTP workload and the bounded-write overload experiment."""
import argparse
import concurrent.futures
import gzip
import json
import math
import os
import platform
import statistics
import subprocess
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from http_client import Server, query
from reference import calculate
from workload import generate, queries

SEED = 1047
EVENTS = 36_000
SEED_EVENTS = 6000
CAMPAIGNS = 8
MINUTES = 360
DUPLICATE_RATE = 0.08
LATE_RATE = 0.12
BATCH = 200
QUERIES = 600
LOADS = {
    "normal": {"write_workers": 3, "read_workers": 5, "pending": 4, "http_threads": 16},
    "overload": {"write_workers": 12, "read_workers": 5, "pending": 2, "http_threads": 24},
}


def histogram(samples):
    ordered = sorted(samples)
    return {f"p{p}_ms": ordered[math.ceil(len(ordered) * p / 100) - 1] / 1e6
            for p in (50, 95, 99)} if ordered else {f"p{p}_ms": None for p in (50, 95, 99)}


def run(binary, root, batches, windows, mode, serialized):
    root.mkdir()
    data = root / "store"
    options = LOADS[mode]
    args = ["--threads", str(options["http_threads"]), "--pending-writes", str(options["pending"])]
    if serialized:
        args.append("--serialize-reads")
    before = time.monotonic_ns()
    with Server(binary, data, root / "http.log", *args) as server:
        launch_ms = (time.monotonic_ns() - before) / 1e6
        for body in batches[:SEED_EVENTS // BATCH]:
            status, response = server.ingest(body)
            assert status == 200 and response["outcome"] == "committed", response
        before_reads = server.metrics()
        start = threading.Event()

        def writer(index):
            start.wait()
            begin = time.perf_counter_ns()
            status, response = server.ingest(batches[index])
            return {"batch": index, "status": status, "ns": time.perf_counter_ns() - begin,
                    "accepted": response.get("accepted", 0), "duplicate": response.get("duplicate", 0),
                    "outcome": response.get("outcome")}

        def reader(index):
            start.wait()
            begin = time.perf_counter_ns()
            status, _ = query(server.port, *windows[index])
            return {"query": index, "status": status, "ns": time.perf_counter_ns() - begin}

        with concurrent.futures.ThreadPoolExecutor(options["write_workers"]) as writers, \
             concurrent.futures.ThreadPoolExecutor(options["read_workers"]) as readers:
            sends = [writers.submit(writer, i) for i in range(SEED_EVENTS // BATCH, len(batches))]
            gets = [readers.submit(reader, i) for i in range(len(windows))]
            begin = time.perf_counter_ns()
            start.set()
            writes = [job.result() for job in sends]
            reads = [job.result() for job in gets]
            seconds = (time.perf_counter_ns() - begin) / 1e9
        metrics = server.metrics()
        assert all(write["status"] in {200, 429} for write in writes), writes
        assert all(read["status"] == 200 for read in reads), reads
        rejected = sum(write["status"] == 429 for write in writes)
        assert bool(rejected) == (mode == "overload"), (mode, rejected)
        assert metrics["campaign_ledger_overload_rejections_total"] == rejected

    # Final oracle validation excludes rejected requests, which made no changes.
    # All duplicate IDs here carry identical payloads, so concurrent ordering is irrelevant.
    accepted_input = root / "successful-input.ndjson"
    with accepted_input.open("wb") as output:
        for body in batches[:SEED_EVENTS // BATCH]:
            output.write(body)
        for write in writes:
            if write["status"] == 200:
                output.write(batches[write["batch"]])
    holdout = windows[::20]
    expected = calculate([accepted_input], holdout, root)
    before = time.monotonic_ns()
    with Server(binary, data, root / "restart.log", *args) as restarted:
        status, _ = restarted.call("GET", "/health/ready")
        assert status == 200
        ready_ms = (time.monotonic_ns() - before) / 1e6
        actual = [query(restarted.port, *request) for request in holdout]
        assert actual == [(200, answer) for answer in expected]
    catalog = Counter(str(row["status"]) for row in writes + reads)
    successes = sum(write["accepted"] for write in writes)
    return {
        "write_status": dict(Counter(str(row["status"]) for row in writes)),
        "read_status": dict(Counter(str(row["status"]) for row in reads)),
        "http_error_rate": (len(writes) + len(reads) - catalog["200"]) / (len(writes) + len(reads)),
        "accepted_events": successes,
        "accepted_events_per_second": successes / seconds,
        "query": histogram([row["ns"] for row in reads if row["status"] == 200]),
        "successful_write": histogram([row["ns"] for row in writes if row["status"] == 200]),
        "peak_rss_kib": metrics["campaign_ledger_peak_rss_kib"],
        "wal_total_bytes": metrics["campaign_ledger_wal_bytes"],
        "wal_growth_bytes": metrics["campaign_ledger_wal_bytes"] - before_reads["campaign_ledger_wal_bytes"],
        "launch_ms": launch_ms, "restart_ready_ms": ready_ms,
        "verified_windows": len(actual),
        "sync_us": metrics["campaign_ledger_wal_sync_microseconds_total"] -
                   before_reads["campaign_ledger_wal_sync_microseconds_total"],
        "query_lock_wait_us": metrics["campaign_ledger_query_lock_wait_microseconds_total"],
        "writes": writes, "reads": reads,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--build-description", required=True)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("runs must be positive")
    args.output.mkdir(parents=True, exist_ok=True)
    generated = [json.dumps(event, separators=(",", ":")).encode() + b"\n"
                 for event in generate(EVENTS, CAMPAIGNS, MINUTES, DUPLICATE_RATE, LATE_RATE, SEED)]
    batches = [b"".join(generated[i:i+BATCH]) for i in range(0, len(generated), BATCH)]
    windows = [[campaign, start, min(start + 5 * 60000, MINUTES * 60000)]
               for campaign, start, _ in queries(QUERIES, CAMPAIGNS, MINUTES, SEED)]
    metadata = {
        "platform": platform.platform(), "cpus": len(os.sched_getaffinity(0)),
        "cpu_model": next((line.split(":", 1)[1].strip()
                           for line in Path("/proc/cpuinfo").read_text().splitlines()
                           if line.startswith("model name")), "unavailable"),
        "filesystem": subprocess.check_output(
            ["findmnt", "-n", "-o", "FSTYPE,OPTIONS", "-T", args.output], text=True).strip(),
        "seed": SEED, "events": EVENTS, "seed_events": SEED_EVENTS,
        "campaigns": CAMPAIGNS, "minutes": MINUTES, "duplicate_probability": DUPLICATE_RATE,
        "late_probability": LATE_RATE, "batch": BATCH, "queries": QUERIES, "runs": args.runs,
        "loads": LOADS, "build": args.build_description,
        "timing": "Loopback HTTP with a new connection per request. Workloads use one WAL sync per admitted batch.",
    }
    runs = {"serial-normal": [], "concurrent-normal": [], "concurrent-overload": []}
    with tempfile.TemporaryDirectory(dir=args.output) as temporary:
        for index in range(args.runs):
            order = list(runs) if index % 2 == 0 else list(reversed(runs))
            for variant in order:
                record = run(args.binary.resolve(), Path(temporary) / f"{variant}-{index}",
                             batches, windows, variant.split("-")[1], variant.startswith("serial"))
                runs[variant].append(record)
                print(variant, index + 1, record["query"], record["write_status"], flush=True)
    summary = {}
    for name, rows in runs.items():
        summary[name] = {key: statistics.median(row[key] for row in rows)
                         for key in rows[0] if isinstance(rows[0][key], (int, float))}
        for kind in ("query", "successful_write"):
            summary[name][kind] = {metric: statistics.median(row[kind][metric] for row in rows)
                                   if all(row[kind][metric] is not None for row in rows) else None
                                   for metric in rows[0][kind]}
        for kind in ("write_status", "read_status"):
            statuses = set().union(*(row[kind].keys() for row in rows))
            summary[name][kind] = {status: statistics.median(row[kind].get(status, 0) for row in rows)
                                   for status in sorted(statuses)}
    with gzip.open(args.output / "runs.json.gz", "wt", encoding="utf-8") as output:
        json.dump({"metadata": metadata, "runs": runs}, output)
    (args.output / "summary.json").write_text(json.dumps({"metadata": metadata, "median": summary}, indent=2) + "\n")


if __name__ == "__main__":
    main()
