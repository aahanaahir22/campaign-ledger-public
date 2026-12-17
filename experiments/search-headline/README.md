# Paid search experiment

This case study tests a price-led hotel headline against a flexibility-led headline. The three deterministic scenarios use simulated traffic and are designed to exercise rollout, inconclusive, and invalid-assignment decisions. The booking service and ad account are fictional.

[Open the live dashboard](https://campaign-ledger-search-experiment.vercel.app/) · [Start with the one-page readout](readout.md) · [Experiment protocol](brief.json) · [DuckDB queries](analysis.sql) · [Python analysis](analyze.py)

## Reproduce the dashboard

From the repository root with Python 3.12:

```sh
python -m pip install duckdb==2.0.1
python -m unittest discover -s experiments/search-headline -v
python experiments/search-headline/build_demo.py /tmp/campaign-ledger-demo/site
python -m http.server 8000 --directory /tmp/campaign-ledger-demo/site
```

Open http://localhost:8000. The build regenerates all row-level CSVs under `/tmp/campaign-ledger-demo/campaign-data` and puts only aggregate cohort and media data in the static site. The dashboard CSV downloads match the selected filters.

To compute the final report from CSVs directly:

```sh
python experiments/search-headline/generate.py /tmp/campaign-data
python experiments/search-headline/analyze.py /tmp/campaign-data /tmp/report.json --suite
```

For an authorized export, normalize UTC timestamps and currency upstream, place its four CSV files in a single directory, and run `analyze.py INPUT OUTPUT --brief approved-protocol.json`. This CLI accepts one campaign experiment per input directory. Omit `--suite` for a single export. Keep real row-level exports outside the public repository.

## Data contract

| Input | Grain and join | Rules |
| --- | --- | --- |
| `assignments.csv` | One row per eligible user, key `user_id` | Arm, enrollment time, market and device are fixed at assignment. The generator hashes the user ID with SHA-256 for a stable split. |
| `events.csv` | One logical impression or click per `event_id`, joined by `user_id` | Identical retries are deduplicated. Conflicting copies or an event before assignment fail validation. |
| `bookings.csv` | One row per `booking_id`, joined by `user_id` | Blank cancellation time means no cancellation was recorded. Booking time must be within 7 days of assignment. |
| `spend.csv` | UTC day × arm × assignment market × device | Integer USD cents. Supply explicit zero rows for known zero spend. An absent row yields unavailable spend and CPA for the affected view. |

Timestamp columns are UTC and the cutoff is inclusive through the end of its date. A cohort enters the primary denominator once its assignment date has had 7 full booking days plus 14 full cancellation days. Cancellations within 14 days of booking exclude that booking. A user with multiple retained bookings contributes one primary success. No recognized platform revenue is in the fixture, so the dashboard has no ROAS.

Attribution is last eligible click per booking, after assignment and within the preceding 7 days. Bookings without an eligible click still count for the randomized outcome. Media CPA uses spend and attributed bookings on matching mature click dates, and cancellation rate is cancellations divided by eligible bookings. SQL aggregates events, bookings, and spend at their intended grain before joining and checks that spend totals reconcile.

## Decision rule

The primary metric is unique confirmed bookers divided by mature assigned users, based on original assignment. The plan assumes a 4% baseline, +0.8 percentage point minimum detectable effect, two-sided 5% significance, and 80% power. The equal-allocation normal approximation requires 10,317 users per arm. The readout reports an unadjusted Newcombe interval from two Wilson score intervals. This interval is descriptive on filtered and interim views. It is not a sequential-testing boundary.

A Pearson chi-square split check at p < 0.001 blocks interpretation for assignment imbalance. A final rollout candidate requires complete follow-up across the planned enrollment window, the planned arm sizes, a positive interval, a point estimate at least +0.8 pp, and a cancellation increase no larger than +3 pp. The cancellation guardrail is illustrative and uses a point estimate. Market and device slices are exploratory and do not issue rollout decisions.

## Hand reconciliation

The small test fixture has one mature control user with three eligible bookings, one canceled. That yields one confirmed booker, two attributed confirmed bookings, and one cancellation. Two clicks on consecutive days are eligible, so both confirmed bookings credit the later click day once each. Control spend is 75¢ plus 125¢ even though there are multiple bookings. One mature treatment user books outside the seven-day window, and another treatment user has a booking that appears only when their cohort matures. See the [test fixture and expected totals](test_analysis.py).
