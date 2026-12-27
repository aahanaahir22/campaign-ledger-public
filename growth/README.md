# Campaign Ledger — Growth Intelligence & Experimentation

[Hosted authenticated workspace](https://campaign-ledger-workspace.vercel.app/) · [Hosted architecture and pilot guide](hosted/README.md) · [Public evidence studio](https://campaign-ledger-evidence-studio.vercel.app/) · [Executive and technical readout](evidence/READOUT.md)

This is the first integrated release candidate for the existing C++20 ledger and
hotel-headline experiment, not a replacement for the v1 demos.

## What to explore

1. Compare the treatment and control on confirmed unique bookers, the primary randomized outcome.
2. Examine the interval, assignment ratio, sample size, follow-up and cancellation gates.
3. Inspect actual C++ HTTP acceptance, a controlled process kill, restart, duplicate replay and an independent raw-source DuckDB query for every occupied arm/day window.
4. Compare the corrected scenario. The source revision changes, prior report approval is rejected locally, and the recommendation is reevaluated.

The public site is an aggregate-only recorded replay. It never accepts customer
records or claims to be a live backend. The browser review interaction is a simulation.
All data and spend are synthetic; no campaign was purchased or customer enrolled.

## Reproduce locally (Linux, Python 3.12, C++20)

From repository root, after the existing README build instructions:

```sh
LEDGER_BINARY="$PWD/build/campaign-ledger-http" python -m unittest discover -s growth -v
python growth/build_demo.py --binary build/campaign-ledger-http --output demo-output/growth
python -m http.server 8000 --bind 127.0.0.1 --directory demo-output/growth
```

Open http://127.0.0.1:8000. The build creates four separate reports plus aggregate
dashboard JSON. Downloaded reports preserve original JSON bytes and can be verified
using `growth/ledger_growth.py:verify_report`.

To run the local operator workflow on an authorized normalized dataset:

```sh
python experiments/search-headline/generate.py demo-data
python growth/ledger_growth.py evaluate demo-data/rollout \
  --protocol experiments/search-headline/brief.json \
  --workspace data/growth --binary build/campaign-ledger-http
python growth/ledger_growth.py review --workspace data/growth \
  --report-id REPORT_ID --actor analyst --action submit
python growth/ledger_growth.py review --workspace data/growth \
  --report-id REPORT_ID --actor reviewer --action approve
```

Replace REPORT_ID with the exact output. Private local artifacts remain inside
`data/growth` (git-ignored). Do not publish real source snapshots or fine-grained
aggregates from customer data without explicit authorization and privacy review.

## Architecture and metric contract

```mermaid
flowchart LR
  A[Four CSV exports + protocol] --> B[Schema + key checks]
  B --> C[SHA-256 source snapshot]
  C --> D[C++20 HTTP event projection]
  D --> E[WAL / kill / restart / duplicate replay]
  C --> F[Independent DuckDB SQL]
  E --> G[Arm-day reconciliation]
  F --> G
  C --> H[Experiment analytics]
  G --> I[Versioned report and decision]
  H --> I
  I --> J[Revision-bound local review]
```

Exactly one CSV or CSV.GZ per table: assignments, events, bookings, spend.
See the original [input contracts](../experiments/search-headline/) for column
definitions. This adapter requires UTC timestamps and USD integer cents;
other currencies and offsets must be normalized upstream. It rejects malformed
data before publishing a snapshot. Gross bookings are projected as C++ conversions,
including bookings outside the eligible randomized outcome window. Confirmed
bookers count unique mature assigned users with a noncanceled eligible booking.
Attributed bookings are a separate media metric. Identical event duplicates are
deduplicated; conflicting IDs are rejected. The v1 HTTP API does not change.

The experimental decision uses the full fixed horizon, planned sample size,
a two-sided Newcombe-Wilson difference interval, allocation-aware Pearson or
small-sample exact binomial balance test, and cancellation point guardrail.
The v2 policy additionally requires the interval lower bound to meet the
predeclared minimum detectable lift. This is more conservative than historical
v1; MDE originally governs power, not proof of commercial superiority. Cancellation
is a point estimate at booking level, not a powered noninferiority test.

A SHA-256 digest identifies source files and the protocol, and a report ID
identifies its content. Content hashes detect accidental changes, not malicious
replacement. Local review is serialized with a Linux advisory lock, requires
distinct operator labels, and rejects a report if it is not current.
It does not authenticate actual identities, preserve an independent tamper-proof
audit trail, prevent an OS user from editing private files or replace a
production database. The local store is a disposable single-process ledger per
snapshot; it is not a continuous multi-tenant ingestion service.

## Release boundaries and rollback

The original two demos, engine, storage, tests and API remain unchanged.
Deploy only the generated aggregate-only site. An independently verified static
demo is safe to publish; never deploy the private operator directory. Revert this
branch or stop serving the new static directory to roll back; no database
migration or irreversible production writes.

Still required for a production release: genuine customer-authorized export
and independent reviewers, authenticated workspace roles and immutable audit log,
persistent hosted ingestion, live monitoring/backups for the new analytical
artifacts, privacy/minimum-cell policy before publishing real aggregates,
connector contracts, cross-currency data, independent statistical reference
suite, accessibility and load/security testing, and full mobile/accessibility verification. Original v1 benchmarks remain historical, not measured v2 latency.
