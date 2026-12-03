# Query performance benchmark

Campaign Ledger compares a full traversal of a campaign's populated minutes with an ordered seek to the start minute, followed by a scan through the requested range. Both executables use the same indexes, storage format, and sync batch size. The baseline switch changes only the range traversal.

## Observed results

The run used an AMD EPYC 7763 environment with nine available logical CPUs, GCC 14.2.0, and an ext4 filesystem. The baseline `gprof` run used 20,000 mixed queries and attributed 73.44% of sampled time to `State::query`. The optimized version uses the same ordered map and starts at `lower_bound(start)`. Narrow ranges can skip most populated minutes. Full-history queries still traverse the campaign's buckets.

| Workload | Variant | Input events/s | Query p50 (µs) | Query p95 (µs) | Narrow p95 (µs) | Whole query CLI (ms) | Peak RSS (MiB) | WAL restart (ms) | Checkpoint restart (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Large | Baseline | 144,271 | 171.11 | 397.46 | 395.17 | 679.0 | 73.0 | 272.4 | 169.0 |
| Large | Optimized | 149,845 | 0.58 | 165.30 | 1.14 | 218.4 | 73.0 | 369.8 | 159.4 |
| Small | Baseline | 166,073 | 12.74 | 26.61 | 26.35 | 37.6 | 7.6 | 13.7 | 12.2 |
| Small | Optimized | 152,738 | 0.27 | 12.98 | 0.41 | 17.9 | 7.6 | 16.5 | 13.3 |

The large workload's mixed-query p95 improved from 397.46 µs to 165.30 µs. The six runs per workload returned identical answers and matched the independently computed DuckDB results across all 3,200 benchmark query cases. Ingest and recovery use the same paths in both executables, so their variation reflects this run rather than a targeted optimization. The result is sensitive to the query mix, dataset and machine.


## Reproduce

Use the prerequisites and virtual environment in the README.

```sh
cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release
cmake --build build-release
cmake -S . -B build-baseline -DCMAKE_BUILD_TYPE=Release -DLEDGER_SCAN_BASELINE=ON
cmake --build build-baseline
python scripts/benchmark.py build-baseline/campaign-ledger \
  build-release/campaign-ledger /tmp/campaign-ledger-benchmark \
  --runs 3 --build-description "GCC $(g++ -dumpfullversion), CMake Release (-O3 -DNDEBUG), C++20"
```

The small workload has 20,000 input events across 5,000 minutes and 1,200 queries. The large workload has 250,000 inputs across 50,000 minutes and 2,000 queries. Both have six campaigns, seed 847, an 8% duplicate probability and a 12% late-arrival probability for new events. The sync batch is 1,000 accepted events. Queries mix 80% ranges up to five minutes, 10% up to an hour, and 10% covering the full horizon. The harness alternates the variant order and uses fresh data directories. Workload generation and DuckDB reference evaluation run outside the timed sections. Every variant and run must match the reference result digest.

Ingest throughput uses input records per second, including duplicates and file sync. Internal query samples exclude process launch, recovery, parsing and JSON output. Restart samples measure the whole `stats` command once without a checkpoint and once with one. The OS page cache is allowed to remain warm. Peak RSS is the maximum of the CLI process’s own Linux VmHWM (resident high-water mark) across ingest, restart, checkpoint creation, checkpoint restart, and the query process. Query percentiles use nearest rank for each run. The table reports the median of three runs per variant.

### Capture the baseline profile

```sh
cmake -S . -B build-profile -DCMAKE_BUILD_TYPE=Release \
  -DLEDGER_SCAN_BASELINE=ON -DCMAKE_CXX_FLAGS=-pg
cmake --build build-profile
profile_dir=$(mktemp -d)
python scripts/workload.py "$profile_dir" --events 250000 --campaigns 6 \
  --minutes 50000 --queries 20000
build-release/campaign-ledger --dir "$profile_dir/db" ingest "$profile_dir/events.ndjson"
build-release/campaign-ledger --dir "$profile_dir/db" checkpoint
project_dir=$PWD
(cd "$profile_dir" &&
  "$project_dir/build-profile/campaign-ledger" --dir db query-many queries.ndjson >/dev/null &&
  gprof "$project_dir/build-profile/campaign-ledger" gmon.out > "$profile_dir/profile.txt")
```

[Raw per-run and per-query samples](benchmarks/runs.json.gz), [machine and workload metadata](benchmarks/summary.json), and the [baseline profile](benchmarks/profile.txt) are included.
