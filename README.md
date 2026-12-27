# Campaign Ledger

**Growth Intelligence & Experimentation (release candidate):** [Authenticated workspace and planning lab](https://campaign-ledger-workspace.vercel.app/) · [Hosted architecture and pilot guide](growth/hosted/README.md) ·  [Open the new public evidence studio](https://campaign-ledger-evidence-studio.vercel.app/) · [integrated evidence workflow](growth/README.md) connects the original C++ ledger to versioned experiment decisions and revision-specific local review. Its new aggregate-only demo is built with the real HTTP service; existing demos remain unchanged.

**Paid search case study.** Compare two hotel ad headlines, inspect booking lift and assignment balance, and decide whether to roll out the change. The reproducible simulation uses 48,000 assigned users per scenario.

[Try the live experiment](https://campaign-ledger-search-experiment.vercel.app/) · [Experiment walkthrough and source](experiments/search-headline/) · [One-page results](experiments/search-headline/readout.md)

[Open the public recovery replay](https://campaign-ledger-sepia.vercel.app/#replay) · [v1.0 release notes](RELEASE-v1.0.md) · [HTTP benchmarks](docs/HTTP_BENCHMARKS.md)

Campaign Ledger is a single-node C++20 analytics service for campaign events. Its HTTP and CLI interfaces share the same minute-level aggregation, event ID deduplication, and write-ahead log. The public browser demo replays captured crash and recovery runs from the Linux service.

| Verified result | Evidence |
|---|---|
| 21 of 21 campaign windows matched DuckDB after five injected process kills | [HTTP crash capture](docs/http-demo/http-capture.json) |
| Normal-load HTTP query p95 fell from 12.92 ms to 5.42 ms with concurrent reads and identical durability settings | [Benchmark method and raw results](docs/HTTP_BENCHMARKS.md) |
| All 600 queries per overload run succeeded while excess write requests received HTTP 429 | [Overload results](docs/HTTP_BENCHMARKS.md) |

Campaign Ledger ingests campaign events, counts impressions, clicks and conversions by minute, and keeps acknowledged events recoverable after a process crash. It includes a deterministic workload generator, an independent DuckDB reference, and reproducible baseline and optimized benchmarks.

[HTTP integration tests](tests/http_integration.py) · [Recorded CI run](https://github.com/aahanaahir22/campaign-ledger-public/actions/runs/47137380501) · [Run the HTTP quickstart](#v10-http-quickstart)

## Build and review in five minutes

Use Linux with a C++20 compiler, Make or Ninja, CMake 3.20+, and Python 3.12. The pinned Python requirements provide the nlohmann/json headers and DuckDB. Run these commands from the repository root with a fresh build directory.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE="$PWD/.venv/bin/python"
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure
python scripts/demo.py build/campaign-ledger
```

The demo acknowledges an initial ingest, kills a writer after a WAL sync, retries the interrupted batch, and compares 21 campaign windows against DuckDB. It also crashes before the WAL sync and on both sides of the checkpoint rename.

### Try the CLI

```sh
printf '%s\n' '{"event_id":"e-1","campaign_id":"launch","event_type":"impression","event_time_ms":0}' |
  build/campaign-ledger --dir demo-data ingest -
build/campaign-ledger --dir demo-data query launch 0 60000
build/campaign-ledger --dir demo-data checkpoint
build/campaign-ledger --dir demo-data stats
```

`ingest` accepts a path or standard input and defaults to a sync batch of 1,000 accepted events. Its final JSON reports `accepted`, `duplicate`, `conflicting`, and `invalid`. Conflicts and invalid records produce line-numbered diagnostics on stderr. They are counted and ingestion continues. A storage or command failure exits nonzero. `query-many FILE` accepts one JSON array `[campaign,start_ms,end_ms]` per line. Add `--timings` for the elapsed nanoseconds inside each in-memory query.

## Data contract

- Each input line is one UTF-8 JSON object with exactly four fields. `event_id` and `campaign_id` are strings of 1–256 UTF-8 bytes. `event_type` is `impression`, `click`, or `conversion`. `event_time_ms` is an integer Unix timestamp. The engine reserves one minute at each signed 64-bit endpoint so minute flooring stays representable.
- Input lines are limited to 65,536 bytes before the newline. Duplicate keys, a byte order mark, malformed UTF-8, unknown fields and invalid field values are rejected.
- The first valid occurrence of an event ID wins across invocations. An identical occurrence increments the duplicate counter. A different campaign, type or timestamp for that ID increments the conflict counter and preserves the first event.
- Late arrivals update their original minute. Queries take a single campaign and increasing minute-aligned bounds in UTC. The lower bound is inclusive and the upper bound is exclusive. Results include counts and CTR as a fraction. CTR is computed from total clicks and impressions in the range and is null for a zero denominator.

## Architecture

```mermaid
flowchart TD
    A["NDJSON input"] --> B["Validation and event ID lookup"]
    B --> C["Write-ahead log"]
    B --> D["Campaign minute buckets"]
    C --> E["Sync and acknowledge"]
    D --> F["Range query"]
    B --> G["Checkpoint state"]
    D --> G
    C --> H["Startup replay"]
    G --> H
    H --> D
```

An event-ID hash table stores the accepted payload for exact deduplication. A second hash table maps campaigns to ordered minute buckets. Lookup is expected O(1) for an event ID and O(log B) for inserting or updating a bucket in a campaign with B populated minutes. The optimized query uses an ordered lookup plus a scan of the K matching buckets, O(log B + K). The baseline walks all B buckets. Memory grows with unique event IDs and populated buckets, plus the stored strings. Creating a checkpoint also requires memory for serialization.

## Durability and scaling

Every invocation takes a nonblocking exclusive Linux `flock` on the data directory, including queries because startup can repair a torn WAL tail. A contending invocation exits nonzero with `data directory is busy`. The directory's parent must exist. Use a local filesystem with working advisory locks, atomic rename and sync semantics.

Only complete, successfully synced batches can contribute to a successful ingest response. Earlier batches may be durable if a later write or sync fails. After an interrupted response, replay the input in the same order. A recovered record can survive in the filesystem cache before a sync, so even a duplicate-only retry syncs before reporting success. A checkpoint syncs the WAL before publishing its snapshot.

Startup validates the checkpoint and the WAL suffix it replays. A final incomplete frame is truncated and the repair is synced. An invalid complete frame, checkpoint checksum mismatch or incompatible version aborts startup with a diagnostic. The WAL remains available for recovery from the beginning after an operator preserves and moves aside a damaged checkpoint. See [storage format and failure model](docs/STORAGE.md) for the covered-prefix integrity limit and the assumptions behind the crash tests.

The current engine keeps exact history and aggregates in memory, retains the complete WAL, and serves one process per directory. Process-crash checks and local benchmarks describe the tested workloads and storage environment. They provide no physical power-cut or multi-host results.

## Review evidence

- [Verification log](docs/VERIFICATION.md)
- [Benchmark report](docs/BENCHMARKS.md)
- [Failure investigation](docs/FAILURE_CASE.md)
- [Storage format](docs/STORAGE.md)

`nlohmann/json` is the C++ JSON parser. CMake uses an installed nlohmann_json package or the headers installed by the pinned Python package. DuckDB is used only in the reference and verification tools. The core engine uses C++20 and Linux facilities for locking, sync, and fault testing.

## v1.0 HTTP quickstart

After the Linux build above, start the service and exercise the real endpoints.

```sh
build/campaign-ledger-http --dir ledger-data
# In a second terminal:
curl -fsS http://127.0.0.1:8080/health/ready
printf '%s\n' '{"event_id":"quickstart","campaign_id":"launch","event_type":"impression","event_time_ms":0}' |
  curl -fsS --data-binary @- http://127.0.0.1:8080/v1/events
curl -fsS 'http://127.0.0.1:8080/v1/campaigns/launch/metrics?start_ms=0&end_ms=60000'
python scripts/http_demo.py build/campaign-ledger-http --output http-evidence
```

The HTTP demo runs its own processes and data on ephemeral ports. It captures
five process kills, retries the affected input, and compares all 21 windows
against DuckDB. Open `http-evidence/http-capture.json` to inspect both engines’
counts for every window. The `http` CTest case also pauses a write before its
log sync, queries the previously committed state, then releases the write and
checks the updated result. Run it separately with
`ctest --test-dir build -R '^http' --output-on-failure`. The [public browser walkthrough](https://campaign-ledger-sepia.vercel.app/#replay)
replays the captured evidence. It also retains the earlier CLI walkthrough.

- [HTTP API](docs/API.md)
- [Service architecture and concurrency](docs/SERVICE_DESIGN.md)
- [Operations, Docker, backups, and rollback](docs/OPERATIONS.md)
- [HTTP benchmarks](docs/HTTP_BENCHMARKS.md)
- [HTTP crash data and logs](docs/http-demo/)
- [Release verification](docs/V1_VERIFICATION.md)

The HTTP dependency is cpp-httplib 0.68.0, vendored with its upstream license.
The standalone service uses that version with C++20 and Linux facilities.
