"""Record process failures and verify recovered HTTP query responses with DuckDB."""

import argparse
import http.client
import json
import signal
import tempfile
from pathlib import Path

from http_client import Server, query
from reference import calculate
from workload import generate, write_ndjson


def record_crash(server, stage, action):
    try:
        action()
    except (http.client.RemoteDisconnected, ConnectionResetError):
        client = "connection closed without a response"
    else:
        if "checkpoint" not in stage:
            raise AssertionError("interrupted write returned a response")
        client = "checkpoint scheduled by SIGUSR1"
    exit_code = server.child.wait(timeout=10)
    assert exit_code == -signal.SIGKILL, server.log.read_text()
    return {"stage": stage, "client": client, "exit_code": exit_code, "signal": "SIGKILL"}


def demo(binary, root):
    db = root / "data"
    first, uncertain, pre_sync = [root / name for name in ("initial.ndjson", "retry.ndjson", "pre-sync.ndjson")]
    events = list(generate(3000, 5, 360, 0.08, 0.12, 847))
    write_ndjson(first, events[:1500])
    write_ndjson(uncertain, events[1500:])
    write_ndjson(pre_sync, [{"event_id": "HTTP-presync", "campaign_id": "campaign-0",
                             "event_type": "conversion", "event_time_ms": 12}])
    with uncertain.open("a") as file:
        file.write(json.dumps(dict(events[0], campaign_id="conflicting-campaign")) + "\n")
        file.write("invalid json\n")

    def aggregate(port, requests):
        rows = [query(port, *window) for window in requests]
        assert all(status == 200 for status, _ in rows), rows
        return [counts for _, counts in rows]

    def post(server, body):
        status, result = server.ingest(body)
        assert status == 200 and result["outcome"] == "committed", result
        return {key: value for key, value in result.items() if key != "records"}

    init = Server(binary, db, root / "01-initial.log")
    with init:
        # The input limit is 1000 records. Submit two bounded batches.
        rows = first.read_bytes().splitlines(keepends=True)
        responses = [post(init, b"".join(rows[:750])), post(init, b"".join(rows[750:]))]
        init.checkpoint()
        from http_client import await_condition
        await_condition(lambda: init.metrics()["campaign_ledger_checkpoints_total"] == 1)

    request_rows = uncertain.read_bytes().splitlines(keepends=True)
    first_chunk, second_chunk = b"".join(request_rows[:750]), b"".join(request_rows[750:])
    with Server(binary, db, root / "02-after-sync.log", fault="after-log-sync") as failed:
        crash = record_crash(failed, "after-log-sync", lambda: failed.ingest(first_chunk))
    with Server(binary, db, root / "03-recover.log") as healthy:
        recovered = next(json.loads(line) for line in healthy.log.read_text().splitlines()
                         if '"recovered"' in line)
        retry = [post(healthy, first_chunk), post(healthy, second_chunk)]
        assert retry[0]["accepted"] == 0
        assert retry[1]["invalid"] == retry[1]["conflicting"] == 1

    with Server(binary, db, root / "04-before-sync.log", fault="before-log-sync") as failed:
        before_sync = record_crash(failed, "before-log-sync", lambda: failed.ingest(pre_sync.read_bytes()))
    with Server(binary, db, root / "05-duplicate-sync.log", fault="after-log-sync") as failed:
        duplicate_sync = record_crash(failed, "duplicate-after-sync", lambda: failed.ingest(pre_sync.read_bytes()))

    with Server(binary, db, root / "06-before-rename.log", fault="checkpoint-before-rename") as failed:
        duplicate_only = post(failed, pre_sync.read_bytes())
        assert duplicate_only["duplicate"] == 1 and duplicate_only["accepted"] == 0
        before_rename = record_crash(failed, "checkpoint-before-rename", failed.checkpoint)
    with Server(binary, db, root / "07-after-rename.log", fault="checkpoint-after-rename") as failed:
        after_rename = record_crash(failed, "checkpoint-after-rename", failed.checkpoint)

    windows = [[f"campaign-{i}", start * 60000, end * 60000] for i in range(5)
               for start, end in [(0, 60), (60, 180), (180, 360), (0, 360)]]
    windows.append(["missing", 0, 60000])
    expected = calculate([first, uncertain, uncertain, pre_sync, pre_sync], windows, root)
    with Server(binary, db, root / "08-final.log") as healthy:
        actual = aggregate(healthy.port, windows)
        assert actual == expected
        ready = healthy.call("GET", "/health/ready")[1]
        assert ready["status"] == "ready"
    evidence = {
        "mode": "recorded_http",
        "initial": responses, "crash": crash, "recovery": recovered, "retry": retry,
        "duplicate_only": duplicate_only, "other_crashes": [before_sync, duplicate_sync, before_rename, after_rename],
        "windows": [{"request": req, "engine": obs, "duckdb": ref}
                    for req, obs, ref in zip(windows, actual, expected, strict=True)],
    }
    (root / "http-capture.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(f"HTTP demo: {len(windows)}/{len(windows)} windows match DuckDB after five process kills")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
        demo(args.binary.resolve(), args.output)
    else:
        with tempfile.TemporaryDirectory() as temporary:
            demo(args.binary.resolve(), Path(temporary))


if __name__ == "__main__":
    main()
