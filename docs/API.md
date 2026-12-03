# HTTP API

The server defaults to `127.0.0.1:8080`. The same data contract applies to the CLI
and HTTP routes. The request body for ingestion is newline-delimited JSON. Each
event ID and campaign ID is a UTF-8 string of 1–256 bytes. Query timestamps are
signed UTC Unix milliseconds. URL-encode campaign IDs used in an HTTP path.

## Ingest

```sh
printf '%s\n' '{"event_id":"example","campaign_id":"launch","event_type":"impression","event_time_ms":0}' |
  curl -sS -H 'Content-Type: application/x-ndjson' --data-binary @- \
    http://127.0.0.1:8080/v1/events
```

```json
{
  "outcome": "committed",
  "accepted": 1,
  "duplicate": 0,
  "conflicting": 0,
  "invalid": 0,
  "records": [{"line": 1, "status": "accepted"}]
}
```

A valid event with the same ID and payload gets `duplicate`. A changed timestamp,
campaign, or event type gets `conflicting` and preserves the first valid event.
Invalid records include an error. Outcomes remain in input order. One body can
contain at most 1 MiB and 1,000 lines, and each line may contain at most 65,536
bytes. A final newline is optional.

| Status | Meaning for ingestion | Client action |
|---|---|---|
| 200 | Batch completed and the WAL sync succeeded. Inspect individual results. | Retain the receipt. Identical retries are safe. |
| 400 | An empty batch or bad request was rejected. | Correct the request. |
| 401 | Configured write credentials were missing or invalid. | Supply the configured token. |
| 413 | Body or record-count limit exceeded. No records from the request were processed. | Split the batch. |
| 429 | Write admission limit reached before processing. | Retry with backoff. The response includes `Retry-After: 1`. |
| 503 | Inspect `outcome`. With `rejected`, this request did not write. With `uncertain`, the outcome must be reconciled after recovery. | Retry the same input after the service is healthy. |
| 507 | The full batch would exceed the WAL cap. No new frames were appended. | Resolve capacity before resubmitting. |

If the connection closes without a receipt, the client should assume an uncertain
outcome. Retry the original event IDs and payloads. A lost response does not imply
that data was lost. The connection queue is also bounded, so severe socket
saturation can result in a closed connection before HTTP handling.

## Read

```sh
curl -sS 'http://127.0.0.1:8080/v1/campaigns/launch/metrics?start_ms=0&end_ms=60000'
```

```json
{"impressions":1,"clicks":0,"conversions":0,"ctr":0.0}
```

Bounds are minute-aligned and half-open. A query reads a single committed
in-memory view. It returns 400 for invalid or repeated bounds and 503 if the
process quarantined an unreliable view after a storage failure. A missing
campaign returns zero counts and null CTR.

## Operations

- `GET /health/live` reports that the HTTP process is responding.
- `GET /health/ready` reports readiness after WAL replay and startup sync. It
  returns 503 after a storage failure, during shutdown, or when the WAL has
  already reached the configured cap. A ready instance can reject an individual
  batch that would exceed the remaining capacity.
- `GET /metrics` exports request latency histograms with fixed route names,
  record outcome counters, pending writes, overload rejections, replay duration,
  WAL size and sync time, query lock wait, checkpoints, and resident memory.
  Counters reset on process restart.
- Set `CAMPAIGN_LEDGER_WRITE_TOKEN` and provide `Authorization: Bearer TOKEN`
  for writes when configured. For a non-loopback listener, configure a token and
  supply `--behind-tls` only when the network is configured to place the service
  behind TLS-terminating ingress. The listener itself speaks HTTP. Restrict the
  upstream listener and operational endpoints to the intended network. Logs use
  fixed route categories and never record headers, event IDs, or request bodies.
