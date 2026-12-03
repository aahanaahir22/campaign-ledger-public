# Serving and committing events

```mermaid
flowchart TD
    A["HTTP ingest"] --> B["Bounded admission and validation"]
    B --> C["One writer"]
    C --> D["Append and sync WAL"]
    D --> E["Publish batch under exclusive state guard"]
    E --> F["Return durable receipt"]
    G["HTTP or local CLI query"] --> H["Read committed minute buckets"]
    E --> H
    C --> I["Publish checkpoint"]
    I --> J["Startup replay"]
    D --> J
    J --> E
```

The HTTP service holds the same directory lock used by the CLI. Run CLI commands
against an offline store or a copy while the service owns the original directory.
The in-process writer mutex serializes requests and checkpoint creation. While a
batch is in the WAL sync phase, read handlers take a shared guard and see the last
committed state. Publishing all accepted records takes the exclusive state
guard. Queries never observe a partial publication. Duplicate-only retries still
sync the WAL before a successful response. The process syncs recovered data at
startup before accepting requests.

A full write batch is one sync group with individual WAL frames. If the client
does not receive a success receipt, a prefix of frames may be visible after
recovery. A retry resolves this without counting previously accepted IDs again.
If applying the already-synced batch to the in-memory view fails, the process
marks the view unhealthy before releasing the state guard. Restart reconstructs
the view from storage. The crash model is a process killed on the same system,
with the filesystem intact.

Checkpoint generation is exclusive with writers and safe with readers because
both are reading committed state during serialization. Queries block only
while a writer publishes a batch. The comparison benchmark includes a
`--serialize-reads` control that also takes the writer lock for each query,
keeping all other code and durability settings identical.

The reviewable v1.0 serves one node and one logical event namespace. The data
directory, memory limits, and WAL lifecycle in the operations runbook determine
this release's capacity.
