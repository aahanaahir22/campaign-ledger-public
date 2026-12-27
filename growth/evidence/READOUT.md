# Growth release candidate: executive and technical readout

**Question:** Would a flexibility-led search ad headline increase confirmed
bookers per eligible assigned user for a weekend hotel search campaign?
**Data:** deterministic simulated experiment (48,000 users in each scenario).
Neither customer adoption, real ad performance nor actual incremental revenue
is claimed.

## Executive recommendation

The rollout fixture supports staged rollout: +2.019 percentage-point observed
lift in confirmed booker rate; 95% Newcombe-Wilson interval +1.623 to +2.417 pp.
The interval clears the predeclared +0.8 pp practical threshold and the
booking-level cancellation point estimate rises only 0.474 pp (limit 3 pp).
Monitor actual CPA/cancellations and obtain a stakeholder decision before real
spend changes. The later synthetic cancellation correction changes the result
to inconclusive (+0.180 pp; 95% interval −0.183 to +0.542 pp). Its cancellation
rate change is +28.623 pp. The original approval is no longer current.

## Engineering evidence

| Scenario | Accepted unique events | Replayed duplicates | Windows matched | Decision |
|---|---:|---:|---:|---|
| Rollout | 70,583 | 70,723 | 70/70 | Stage rollout |
| Inconclusive | 70,089 | 70,229 | 70/70 | Inconclusive |
| Assignment imbalance | 70,840 | 70,980 | 70/70 | Investigate data quality |
| Corrected cancellations | 70,583 | 70,723 | 70/70 | Inconclusive |

Each scenario used the actual built HTTP binary with 500-event batches, one
SIGKILL after acknowledged writes, restart on the same store, and replay of
all original records (including identical duplicates). All four admitted
zero new events during replay. DuckDB independently grouped raw input records
by arm and UTC date; each occupied window agreed with ledger counts. Gross
booking placements are intentionally not confirmed unique experimental bookers.
The source hashes, protocol, calculations and all arm/day comparisons are
downloadable in the public replay.

## Performance (local single run, not a production SLO)

A separate clean four-scenario replay on Linux x86_64 / Python 3.12.16 took
20.691 seconds wall clock, including fixture generation, validation, ingestion,
kill/restart, replay, SQL reconciliation, report and static asset generation.
Python and descendants' Linux child maximum RSS was 171,276 KiB (not aggregate
simultaneous process memory). See [raw measurement](local-benchmark.json).
This is one local observation rather than a throughput, load, tail latency or
cloud performance guarantee. Existing C++ HTTP p95 benchmarks remain documented
separately at [HTTP_BENCHMARKS.md](../../docs/HTTP_BENCHMARKS.md).

Reproduce:
```sh
python growth/benchmark.py --binary build/campaign-ledger-http \
  --output demo-output/growth-benchmark --results demo-output/benchmark.json
```

## Release verification

- Existing C++ CTest 5/5 and experiment Python tests 5/5 passed locally.
- Growth tests 7/7 passed, including real HTTP integration, same-content
  idempotency, changed snapshot detection, unequal allocation, assignment
  imbalance, report checksums and stale approval rejection.
- All four report checksums verified locally.
- Initial branch CI passed both existing Campaign Ledger CI and Growth evidence.
- [Public aggregate demo](https://campaign-ledger-evidence-studio.vercel.app/)
  published separately; existing deployment links remain valid.
- Desktop browser test exercised the four scenarios and a simulated review.
  Full mobile, accessibility, security, independent stats reference and
  production authorization are not yet acceptance gates met.

See the [scope and limitations](../README.md). There is no production customer
pilot, no real multi-user authentication and no hosted continuous ingestion.
