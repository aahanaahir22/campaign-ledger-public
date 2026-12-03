"""Copy an offline database or restore a verified backup to a new directory."""

import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

FILES = ("events.wal", "checkpoint.bin")


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checksum(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def inventory(directory):
    return {name: checksum(directory / name) for name in FILES if (directory / name).is_file()}


def publish(source, destination):
    libc = ctypes.CDLL(None, use_errno=True)
    # AT_FDCWD = -100, RENAME_NOREPLACE = 1 on Linux.
    if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)
    fsync_directory(destination.parent)


def transfer(mode, binary, source, destination):
    source = source.resolve(strict=True)
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if source == destination or source in destination.parents:
        raise ValueError("destination must be outside the source directory")

    stage = Path(tempfile.mkdtemp(prefix=".ledger-backup-", dir=destination.parent))
    try:
        lock = os.open(source, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            files = inventory(source)
            if "events.wal" not in files:
                raise ValueError("source is missing events.wal")
            if mode == "restore":
                manifest = json.loads((source / "manifest.json").read_text())
                if manifest != {"format": 1, "sha256": files}:
                    raise ValueError("backup checksum or manifest mismatch")
            for filename in files:
                with (source / filename).open("rb") as original, (stage / filename).open("xb") as output:
                    shutil.copyfileobj(original, output)
                    output.flush()
                    os.fsync(output.fileno())
        finally:
            os.close(lock)

        result = subprocess.run([binary.resolve(), "--dir", stage, "stats"], check=True,
                                text=True, capture_output=True, timeout=60)
        stats = json.loads(result.stdout)
        if stats["tail_bytes_removed"]:
            raise ValueError("source contains a torn WAL tail; recover the source before backing it up")

        # Validate all frames, including the WAL prefix normally covered by the checkpoint.
        checkpoint = stage / "checkpoint.bin"
        hidden = stage / "checkpoint.verify"
        if checkpoint.exists():
            checkpoint.rename(hidden)
            replay = subprocess.run([binary.resolve(), "--dir", stage, "stats"], check=True,
                                    text=True, capture_output=True, timeout=60)
            counts = json.loads(replay.stdout)
            if counts["tail_bytes_removed"] or any(counts[key] != stats[key]
                                                   for key in ("unique_events", "campaigns", "buckets", "log_bytes")):
                raise ValueError("full WAL replay disagrees with checkpoint")
            hidden.rename(checkpoint)
        if inventory(stage) != files:
            raise ValueError("copied storage disagrees with source hashes")
        with (stage / "manifest.json").open("x") as manifest:
            json.dump({"format": 1, "sha256": files}, manifest, indent=2)
            manifest.write("\n")
            manifest.flush()
            os.fsync(manifest.fileno())
        fsync_directory(stage)
        publish(stage, destination)
        return stats
    finally:
        if stage.exists():
            shutil.rmtree(stage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("backup", "restore"))
    parser.add_argument("binary", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(transfer(args.mode, args.binary, args.source, args.destination)))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        detail = getattr(error, "stderr", None)
        parser.exit(1, f"{detail.strip() if detail else error}\n")
