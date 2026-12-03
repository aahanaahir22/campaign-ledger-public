# v1.0 release verification

## Baseline before changes

The original archive was extracted unchanged and imported as revision
`96df9c3b46bddc7138aa4ac0f9678a5c4185178b`. The original private replay source
was resolved at `134c1f4c39461e78590b432b2ff063e9c8da95ec`. The ZIP and its checksum
are documented in [Operations](OPERATIONS.md).

On that extraction, the following succeeded before the service code was added:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure
python scripts/demo.py build/campaign-ledger
cmake -S . -B build-scan -DCMAKE_BUILD_TYPE=Release -DLEDGER_SCAN_BASELINE=ON
cmake --build build-scan --parallel 2
python scripts/benchmark.py build-scan/campaign-ledger build/campaign-ledger docs/v1-baseline \
  --runs 3 --build-description 'GCC 14.2.0 Release (-O3 -DNDEBUG), original CLI baseline'
```

The original Release suite passed 3/3. Its crash demo matched all 21 DuckDB
windows. The rerun yielded 448.13 µs versus 179.91 µs mixed-query p95 for the
250,000-record input. Raw rerun results are in [v1-baseline](v1-baseline/).

## Release checks

| Check | Observed result |
|---|---|
| Clean Release build and CTest | Five groups covering engine units, CLI, CLI crash/reference, HTTP integration, and HTTP crash/reference. |
| HTTP durability demo | Five SIGKILL cases and 21/21 campaign windows equal to DuckDB. See [capture](http-demo/http-capture.json) and adjacent JSON logs. |
| Concurrency and restore | HTTP tests held a write before sync, checked the previous committed view during the hold, verified batch visibility after release, and forced 429 admission rejection. Online checkpoint reads and offline restore plus replay passed. |
| Compatibility | Upgraded HTTP server read the old checkpoint/WAL fixture. The original CLI also read the HTTP demo store and reported 2,802 events. |
| HTTP benchmark | Three runs each for the serialized control, concurrent mode and overload. Every run verified 30 held-out post-restart windows against DuckDB. |
| Sanitizers | AddressSanitizer/UndefinedBehaviorSanitizer 5/5 with local leak detection disabled. ThreadSanitizer 5/5 on the same machine. |
| Container | Dockerfile and CI smoke test are included. This executor has no Docker-compatible runtime to run the container build locally. |
| Browser | Verified both replay pages, crash and verification steps, campaign filter, and the overload selector in the browser preview. |

Build locally with GCC 14.2.0, Python 3.12 and the pinned requirements. For the
sanitizer reruns:

```sh
cmake -S . -B build-asan -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS_DEBUG=-g1 -DLEDGER_SANITIZE=ON
cmake --build build-asan --parallel 1
ASAN_OPTIONS=detect_leaks=0:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1 \
  ctest --test-dir build-asan --output-on-failure
cmake -S . -B build-tsan -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS_DEBUG=-g1 -DLEDGER_THREAD_SANITIZE=ON
cmake --build build-tsan --parallel 1
TSAN_OPTIONS=halt_on_error=1 ctest --test-dir build-tsan --output-on-failure
```

The local LeakSanitizer setting is carried over from the original environment's
runtime restriction. The CI workflow uses its default leak detection setting.
