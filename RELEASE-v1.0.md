# Campaign Ledger v1.0

This release adds a single-node C++20 HTTP service on the verified CLI engine.
It supports durable, retryable ingestion and committed campaign queries while
the writer is syncing a batch. It also includes bounded write admission, a
WAL quota, metrics and health endpoints, offline backup and restore, a Docker
setup, and a released browser replay of captured HTTP results.

- [Quickstart](README.md)
- [HTTP API](docs/API.md) and [operations](docs/OPERATIONS.md)
- [Architecture and trade-offs](docs/SERVICE_DESIGN.md)
- [Benchmark report and raw measurements](docs/HTTP_BENCHMARKS.md)
- [Verification and captured failures](docs/V1_VERIFICATION.md)
- [Private browser demo](https://campaign-ledger-sepia.vercel.app/)

The process-crash demo matched DuckDB for all 21 windows following five
injected process kills. Median normal-load HTTP query p95 was 5.42 ms with
concurrent committed reads versus 12.92 ms with serialized reads, using the
same inputs and durability settings. The release stays single-node, retains
full WAL history, and uses an in-memory index with an explicit storage budget.
