# Verification log

The project was built in phases on Linux with GCC 14.2.0, CMake 4.5.1, Python 3.12.16, nlohmann/json 3.12.0, and DuckDB 2.0.1. Paths below use the repository root and the setup from the README.

| Phase | Commands | Result and scope |
|---|---|---|
| 1. Event contract | `build-release/ledger-unit` and the README's `ingest` and `query` commands | Unit checks passed. A direct CLI smoke test accepted one event and reported one duplicate. Negative and half-open minute boundaries are exercised in the test suite. |
| 2. CLI and state | `python tests/cli.py build-release/campaign-ledger` (via CTest) | Checked the JSON contract and line diagnostics, competing directory lock, late events, zero-impression CTR, checkpoint reopen, torn headers and payloads, and errors for file corruption or incompatible WAL format. |
| 3. Durability and 4. SQL reference | `python scripts/demo.py build-release/campaign-ledger` | Injected process kills before and after WAL sync and on both sides of checkpoint rename. The final state matched DuckDB for all 21 requested windows. The benchmark verifies a second and third workload against DuckDB. |
| 5. Profiling and benchmark | Run the commands in [BENCHMARKS.md](BENCHMARKS.md). | Profiled the full-scan baseline, compared three runs per variant and workload with identical sync settings, and retained results and profiling output. |
| 6. Release and sanitizers | `ctest --test-dir build-release --output-on-failure` and the sanitizer commands below. | All three test groups passed for the optimized Release, baseline Release and local sanitizer build. The included GitHub Actions workflow defines Linux Release and sanitizer jobs. |

## Sanitizers

```sh
cmake -S . -B build-sanitize -DCMAKE_BUILD_TYPE=Debug -DLEDGER_SANITIZE=ON
cmake --build build-sanitize
ASAN_OPTIONS=detect_leaks=0:halt_on_error=1 UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
  ctest --test-dir build-sanitize --output-on-failure
```

AddressSanitizer and UndefinedBehaviorSanitizer stayed enabled locally. The first attempt hit a LeakSanitizer runtime error in this environment, so the local rerun disabled leak detection. The CI definition leaves leak detection at its default.

The delivered archive was extracted into a fresh directory and the Release build and all three CTest groups were checked from that copy.
