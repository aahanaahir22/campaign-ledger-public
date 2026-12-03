"""Black-box CLI tests for the event contract and on-disk recovery boundaries."""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BINARY = Path(sys.argv[1]).resolve()


def event(event_id, time, kind="impression", campaign="launch"):
    return json.dumps({"event_id": event_id, "campaign_id": campaign,
                       "event_type": kind, "event_time_ms": time}).encode()


def run(directory, *args, data=None, error=None):
    result = subprocess.run([BINARY, "--dir", directory, *map(str, args)], input=data,
                            capture_output=True, timeout=15)
    if error is not None:
        assert result.returncode != 0 and error.encode() in result.stderr, result
        return result
    assert result.returncode == 0, result
    return json.loads(result.stdout), result.stderr


def ingest(directory, *records):
    return run(directory, "ingest", "-", data=b"\n".join(records))


def main(root):
    database = root / "contract"
    first = event("a", 0)
    summary, errors = ingest(database, first, first, event("a", 60_000), b"bad",
                             event("b", 59_999, "click"), event("c", 60_000, "conversion"))
    assert summary == {"accepted": 3, "conflicting": 1, "duplicate": 1, "invalid": 1}, summary
    assert b"line 3: conflict" in errors and b"line 4: invalid" in errors, errors
    assert run(database, "query", "launch", 0, 60_000)[0] == {
        "impressions": 1, "clicks": 1, "conversions": 0, "ctr": 1.0}
    assert run(database, "query", "launch", 60_000, 120_000)[0]["conversions"] == 1
    assert run(database, "query", "missing", 0, 60_000)[0] == {
        "impressions": 0, "clicks": 0, "conversions": 0, "ctr": None}
    for start, end in ((1, 60_000), (0, 0), (60_000, 0)):
        run(database, "query", "launch", start, end, error="minute-aligned")
    run(database, "stats", "extra", error="Usage")

    run(database, "checkpoint")
    assert run(database, "stats")[0]["replayed_events"] == 0
    assert ingest(database, first, event("d", 1), event("e", -1, "click"))[0] == {
        "accepted": 2, "conflicting": 0, "duplicate": 1, "invalid": 0}
    assert run(database, "stats")[0]["replayed_events"] == 2
    assert run(database, "query", "launch", -60_000, 60_000)[0] == {
        "impressions": 2, "clicks": 2, "conversions": 0, "ctr": 1.0}

    # Exactly 65,536 bytes is legal. The next oversized record is isolated.
    valid = event("limit", 10)
    padded = valid + b" " * (65_536 - len(valid))
    duplicate_keys = valid.replace(b'"event_id":', b'"event_id":"oops","event_id":')
    summary, errors = ingest(database, padded, b" " * 80_000, padded + b" ", duplicate_keys,
                             valid + b"\x00garbage", b"\xef\xbb\xbf" + valid, event("last", 0))
    assert summary == {"accepted": 2, "conflicting": 0, "duplicate": 0, "invalid": 5}, (summary, errors)

    fd = os.open(database, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(database, "stats", error="data directory is busy")
    finally:
        os.close(fd)

    for trim in (2, 28):
        target = root / f"truncated-{trim}"
        ingest(target, first, event("tail", 20))
        log = target / "events.wal"
        clean_size = log.stat().st_size
        with log.open("r+b") as output:
            output.truncate(clean_size - trim)
        state = run(target, "stats")[0]
        assert state["unique_events"] == 1 and state["tail_bytes_removed"] > 0, state
        assert ingest(target, event("tail", 20))[0]["accepted"] == 1
        assert run(target, "stats")[0]["unique_events"] == 2

    for name, offset, expected in (
        ("payload", -5, "WAL checksum mismatch"),
        ("length", 24, "invalid WAL frame header"),
        ("version", 7, "incompatible WAL format"),
    ):
        target = root / name
        ingest(target, first)
        log = target / "events.wal"
        contents = bytearray(log.read_bytes())
        contents[offset] ^= 1
        log.write_bytes(contents)
        run(target, "stats", error=expected)
        assert log.read_bytes() == contents

    target = root / "bad-checkpoint"
    ingest(target, first)
    run(target, "checkpoint")
    checkpoint = target / "checkpoint.bin"
    contents = bytearray(checkpoint.read_bytes())
    contents[-1] ^= 1
    checkpoint.write_bytes(contents)
    run(target, "stats", error="checkpoint checksum mismatch")
    (target / "events.wal").unlink()
    run(target, "stats", error="WAL is missing")
    print("CLI event semantics, locking, checkpoint reload, torn tails and corruption checks passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        main(Path(directory))
