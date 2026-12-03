"""Check live endpoints, consistent concurrent reads, restore, and compatibility."""

import concurrent.futures
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from backup import transfer
from http_client import Server, await_condition, query
from reference import calculate

HTTP, CLI = (Path(argument).resolve() for argument in sys.argv[1:])


def event(id, time=0, kind="impression", campaign="launch"):
    return json.dumps({"event_id": id, "campaign_id": campaign, "event_time_ms": time, "event_type": kind}).encode() + b"\n"


def success(item):
    code, result = item
    assert code == 200, item
    return result


def contracts(root):
    token = "synthetic-integration-token"
    with Server(HTTP, root / "protocol", root / "protocol.log", token=token) as server:
        assert server.ingest(event("a"))[0] == 401
        assert server.ingest(event("a"), "wrong")[0] == 401
        assert server.ingest(b" " * ((1 << 20) + 1), token)[0] == 413
        assert server.ingest(b"bad\n" * 1001, token)[0] == 413
        assert server.ingest(b"", token)[0] == 400
        assert query(server.port, "launch", 1, 60000)[0] == 400
        assert query(server.port, "launch", 60000, 60000)[0] == 400
        batch = event("a") + event("a") + event("a", 60000) + b"bad\n" + event("b", -1, "click") + event("c", 60000, "conversion")
        outcomes = success(server.ingest(batch, token))
        assert [r["status"] for r in outcomes["records"]] == [
            "accepted", "duplicate", "conflicting", "invalid", "accepted", "accepted"]
        assert success(query(server.port, "launch", -60000, 0)) == {
            "impressions": 0, "clicks": 1, "conversions": 0, "ctr": None}
        assert success(query(server.port, "launch", 0, 60000))["impressions"] == 1
        assert success(query(server.port, "launch", 60000, 120000))["conversions"] == 1
        success(server.ingest(event("late", 59_999), token))
        assert success(query(server.port, "launch", 0, 60000))["impressions"] == 2
        success(server.ingest(event("slash", campaign="a/b"), token))
        assert success(query(server.port, "a/b", 0, 60000))["impressions"] == 1
    assert token not in (root / "protocol.log").read_text()
    with Server(HTTP, root / "quota", root / "quota.log", "--wal-max-bytes", "27") as server:
        response = server.ingest(event("a"))
        assert response[0] == 507 and response[1]["outcome"] == "rejected", response
        assert success(query(server.port, "launch", 0, 60000))["impressions"] == 0

    result = subprocess.run([HTTP, "--dir", root / "network", "--bind", "0.0.0.0"],
                            capture_output=True, timeout=8)
    assert result.returncode != 0 and b"non-loopback" in result.stderr


def concurrency(root):
    data = root / "concurrent"
    hold = root / "held-write"
    original = b"".join(event(f"seed-{i}") for i in range(20))
    newer = b"".join(event(f"overlap-{i}") for i in range(250)) + b"".join(event(f"click-{i}", 0, "click") for i in range(50))
    first = root / "truth-initial.ndjson"
    second = root / "truth-concurrent.ndjson"
    first.write_bytes(original)
    second.write_bytes(newer)
    with Server(HTTP, data, root / "seed.log") as server:
        success(server.ingest(original))
    with Server(HTTP, data, root / "parallel.log", "--threads", "6", "--pending-writes", "2",
                hold=("before-sync", hold)) as server:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            writing = pool.submit(server.ingest, newer)
            await_condition(lambda: hold.with_suffix(".entered").exists())
            retry = pool.submit(server.ingest, newer)
            await_condition(lambda: server.metrics()["campaign_ledger_pending_writes"] == 2)
            overloaded = server.ingest(newer)
            assert overloaded[0] == 429 and overloaded[1]["outcome"] == "rejected"
            for _ in range(5):
                assert success(query(server.port, "launch", 0, 60000))["impressions"] == 20
            hold.with_suffix(".release").touch()
            observed = [success(query(server.port, "launch", 0, 60000)) for _ in range(15)]
            assert all((row["impressions"], row["clicks"]) in {(20, 0), (270, 50)} for row in observed)
            assert success(writing.result())["accepted"] == 300
            assert success(retry.result())["duplicate"] == 300

    hold = root / "held-checkpoint"
    with Server(HTTP, data, root / "checkpoint.log", hold=("checkpoint", hold)) as server:
        server.checkpoint()
        await_condition(lambda: hold.with_suffix(".entered").exists())
        assert success(query(server.port, "launch", 0, 60000))["impressions"] == 270
        hold.with_suffix(".release").touch()
        await_condition(lambda: server.metrics()["campaign_ledger_checkpoints_total"] == 1)

    backup, restored = root / "backup", root / "restored"
    transfer("backup", CLI, data, backup)
    transfer("restore", CLI, backup, restored)
    expected = calculate([first, second, second], [["launch", 0, 60000]], root)[0]
    with Server(HTTP, restored, root / "restored.log") as server:
        assert success(server.ingest(newer))["duplicate"] == 300
        assert success(query(server.port, "launch", 0, 60000)) == expected
    with (backup / "events.wal").open("ab") as output:
        output.write(b"x")
    try:
        transfer("restore", CLI, backup, root / "bad-restore")
    except ValueError as issue:
        assert "checksum" in str(issue)
    else:
        raise AssertionError("accepted damaged backup")


def compatibility(root):
    fixture = ROOT / "tests" / "fixtures"
    data = root / "old-format"
    shutil.copytree(fixture / "prior-store", data)
    with Server(HTTP, data, root / "prior.log") as server:
        request = [("archive", 0, 120000)]
        expected = calculate([fixture / "prior-events.ndjson"], request, root)[0]
        assert success(query(server.port, *request[0])) == expected
        assert success(server.ingest((fixture / "prior-events.ndjson").read_bytes()))["duplicate"] == 3

    for kind, file, offset in (
        ("wal-corrupt", "events.wal", -1), ("checkpoint-corrupt", "checkpoint.bin", -1),
    ):
        bad = root / kind
        shutil.copytree(fixture / "prior-store", bad)
        if file == "events.wal":
            (bad / "checkpoint.bin").unlink()
        path = bad / file
        content = bytearray(path.read_bytes())
        content[offset] ^= 1
        path.write_bytes(content)
        failed = subprocess.run([HTTP, "--dir", bad, "--port", "0"], capture_output=True, timeout=8)
        assert failed.returncode != 0 and b"checksum mismatch" in failed.stderr

    tail = root / "tail"
    shutil.copytree(fixture / "prior-store", tail)
    with (tail / "events.wal").open("ab") as output:
        output.write(b"\x01\x02")
    with Server(HTTP, tail, root / "tail.log") as server:
        assert success(query(server.port, "archive", 0, 120000))["impressions"] == 1
        assert '"tail_repaired_bytes":2' in server.log.read_text()


with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    contracts(root)
    concurrency(root)
    compatibility(root)
    print("HTTP contracts, concurrent visibility, overload, restore and old-format fixtures passed")
