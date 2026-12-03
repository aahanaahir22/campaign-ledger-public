# Duplicate-only retries must sync

The initial ingestion path synced when it had newly accepted records. That looked sufficient until I followed a retry after a process kill before the sync. The new process can read the prior writer's complete records from the Linux page cache. Every retried record then looks like a duplicate, even though the previous process never reached its durability boundary. Returning success in this case would acknowledge data without asking the filesystem to make it durable.

The fix makes a duplicate-only ingest sync the WAL before reporting success. Checkpointing also syncs its WAL before publishing a snapshot that points into it.

The crash demo writes an event and kills the writer just before sync. It retries the same event with a fault set just after sync. That retry must reach the second fault point even though it adds zero records, which catches the original error in the CLI path. The final successful retry reports one duplicate, and DuckDB verifies that the event contributes exactly once.
