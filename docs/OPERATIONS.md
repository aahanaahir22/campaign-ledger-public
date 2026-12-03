# Operations and recovery

Run a single process per data directory. Default limits are 8 HTTP workers,
4 admitted write requests including the active writer, a connection-task queue
of twice the thread count, and a 256 MiB logical WAL budget. The process accepts
one HTTP request per connection and uses five-second socket read/write timeouts.
Configure `--threads`, `--pending-writes`, and `--wal-max-bytes` on startup.
Admission leaves at least two worker slots outside the write queue. Local
filesystem stalls can delay completion beyond a socket timeout.

Use a local Linux filesystem that supports directory locks, atomic rename, and
sync. The WAL limit covers the WAL alone. Provision separate space for the
checkpoint, its temporary copy, and backups. Use enough memory for accepted IDs,
minute buckets, in-flight data and checkpoint serialization. The limit is a
capacity bound on durable inputs, not an RSS limit. The service keeps the full
WAL and exact ID history. Raise the budget only after checking memory and disk
headroom.

## Checkpoint and shutdown

```sh
kill -USR1 "$ledger_pid"
curl -fsS http://127.0.0.1:8080/metrics
kill -TERM "$ledger_pid"
wait "$ledger_pid"
```

SIGUSR1 requests an online checkpoint and logs its duration. It serializes
against writes and allows readers to continue. SIGINT or SIGTERM stops accepting
new connections and drains work already queued by the HTTP pool. A sync may
still complete after a client disconnects. A client with no response can safely
repeat the original input. Diagnose storage failures and restart from known
good media before retrying. The service fails data requests closed after a
storage error and rebuilds its indexes on restart.

## Back up and restore

Stop the service before backing up. The utility takes the data directory lock
and refuses to copy a directory in active use. It copies the WAL and optional
checkpoint, verifies the copied data through the CLI, checks the whole WAL
through replay, and publishes the destination with a manifest of file hashes.

```sh
python scripts/backup.py backup build/campaign-ledger ./ledger-data ./ledger-backup
python scripts/backup.py restore build/campaign-ledger ./ledger-backup ./restored-data
build/campaign-ledger --dir ./restored-data stats
build/campaign-ledger-http --dir ./restored-data
```

The restore path validates the manifest and publishes to a new destination.
If the source has a torn tail, restart the engine to repair it before creating
a backup. Preserve a copy of damaged data before attempting diagnostics. The
integration test backs up, restores, replays the input, and compares the
restored data against DuckDB.

## Format and rollback

The HTTP service retains the previous CLI's `CLDGR001` WAL and `CLCHK001`
checkpoint formats. The original release generated the compatibility fixture
under `tests/fixtures/prior-store`. No migration is required. To return to the
old version, stop the service and open a restored copy with the original CLI.
Keep the original data separate until the prior CLI has verified the copy.

The original CLI release generated the compatibility fixtures under `tests/fixtures/prior-store`.
Its SHA-256 is `21f3b338e012591d9c236b45e7ee85ec509b9e99e95767553eba371cd507286e`.
The import commit is `96df9c3b46bddc7138aa4ac0f9678a5c4185178b`.

## Container

```sh
docker build -t campaign-ledger:v1 .
docker volume create ledger-data
docker run --name campaign-ledger --network host -v ledger-data:/data campaign-ledger:v1
```

Use Docker on Linux. Host networking preserves the default loopback address on
the host. The image runs as UID 65532. For a bind mount, use a writable data
directory owned by that UID. Named volumes inherit the image directory
ownership when initialized. Docker CI builds the pinned-base image and sends
real ingest and query requests to it. For a stop-and-drain, give Docker a stop
timeout appropriate for your storage and workload.
