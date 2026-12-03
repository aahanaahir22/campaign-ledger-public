# CLI release data fixture

The original CLI imported as revision `96df9c3b46bddc7138aa4ac0f9678a5c4185178b`
wrote these exact files by running `ingest tests/fixtures/prior-events.ndjson`
and `checkpoint` on a new directory. The HTTP tests copy this fixture before
opening it. The WAL and checkpoint remain in format 001.
