# HTTP benchmark

The normal workload compares concurrent committed reads with a control that takes
the writer lock before reading. Both modes use the same executable, one writer,
one WAL sync per admitted batch, and the same input and query windows. The
overload case increases writers from 3 to 12 and reduces the admission limit
from 4 to 2. A rejected write is counted separately from a committed batch.

| Variant | p50 query (ms) | p95 query (ms) | p99 query (ms) | p95 write (ms) | Accepted events/s | Peak RSS (MiB) | WAL growth (MiB) | Ready after restart (ms) | HTTP 429 writes / 150 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Serialized normal | 4.90 | 12.92 | 21.50 | 20.65 | 42,407 | 10.1 | 1.21 | 26.1 | 0 |
| Concurrent normal | 2.39 | 5.42 | 10.43 | 17.59 | 50,348 | 10.1 | 1.21 | 30.5 | 0 |
| Concurrent overload | 1.67 | 8.17 | 13.04 | 20.18 | 23,749 | 9.3 | 0.32 | 15.2 | 112 |

Each row reports medians across three runs. Successful query and write latencies
include loopback HTTP, request and response transfer, and client parsing. The
workload excludes generator time and service startup. Startup and restart
samples include launching the process, binding its socket, and making a health
request. WAL growth is measured during the workload. Resident memory is the
server process's Linux resident high-water mark.

Instrumentation attributed **1818 ms** of cumulative
query-thread wait per normal run to the serialized read path. The concurrent
committed view measured **8.7 ms** under the
same probes, while normal-load query p95 moved from
**12.92 ms to 5.42 ms**.
The trade-off is a separate state guard and a short publication window during
which readers wait. This is a loopback result on the measured machine.

Both normal modes returned HTTP 200 for all 150 workload write batches and all
600 queries in every run. The overload case still returned HTTP 200 for all 600
queries in each run and returned a median of 112 HTTP 429
responses for writes. Its median HTTP error rate across all requests was
14.9%, attributable to 429 responses. All nine runs
matched DuckDB for 30 restarted query windows each.

## Reproduce

```sh
python scripts/http_benchmark.py build/campaign-ledger-http http-results --runs 3 \
  --build-description "GCC $(g++ -dumpfullversion), C++20 Release (-O3 -DNDEBUG), cpp-httplib 0.68.0"
```

The seed is 1047. Generate 36,000 input records with 8% duplicate probability and
12% late-arrival probability among new events, across eight campaigns and 360
minutes. The first 6,000 records populate the initial store, and the timed stage
submits 30,000 records in batches of 200 alongside 600 five-minute queries. The
processor model, filesystem, request settings, raw query and write samples, and
exact parameters are included in [summary.json](v1-http/summary.json) and
[runs.json.gz](v1-http/runs.json.gz). The older in-memory query benchmark remains
separate in [BENCHMARKS.md](BENCHMARKS.md).
