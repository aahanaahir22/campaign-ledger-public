# Storage format and failure model

All multibyte integers are little-endian. Signed timestamps store their 64-bit two's complement representation. IDs encode a 16-bit byte length followed by UTF-8 bytes. An event payload is event ID, campaign ID, an 8-bit type, and an event timestamp. Type values 0, 1 and 2 correspond to impressions, clicks and conversions.

## Write-ahead log

The first 24 bytes contain the eight-byte format marker `CLDGR001` and a randomly generated 16-byte log identity. Each record contains a 32-bit payload length, a 32-bit CRC-32 of the length field, the event payload, and a 32-bit CRC-32 of the payload. Minimum and maximum payload sizes follow from the ID limits. All appends occur under the directory lock.

A final fragment shorter than a full header is treated as interrupted. A valid header with too few trailing bytes for the announced payload and checksum is also treated as interrupted. Recovery truncates back to the start of that fragment and syncs the truncation. A complete bad header, invalid payload, or mismatched payload checksum fails recovery. The separate length checksum prevents a damaged length field from turning ordinary corruption in a complete header into apparent truncation.

## Checkpoint

The file starts with the eight-byte marker `CLCHK001` and a 32-bit payload checksum. The payload contains the WAL identity, byte offset at a record boundary, exact accepted-event entries, and populated bucket counts. Event and bucket sections carry 64-bit entry counts. A bucket encodes the campaign ID, minute timestamp and three 64-bit counts.

After syncing the WAL, checkpoint publication writes a temporary file, syncs it, renames it over the old checkpoint and syncs the directory. If a process dies before the rename, the previous checkpoint or full log is still available. If it dies after the rename, startup can read the complete replacement. A stale temporary file is ignored during startup and replaced during the next checkpoint.

Normal recovery uses the checkpoint as authority for its covered WAL prefix and verifies the frames in the suffix. It does not rescan the prefix for latent corruption. For a full WAL verification, stop other users of the data directory, preserve the original database directory, make a copy, move the checkpoint out of that copy, and run `stats` against the copy.

## Guarantees

- A successful ingest response follows a successful sync of the relevant WAL writes. A conflict or malformed record stays out of the WAL.
- This is first-valid-event semantics per ID. A batch may be partly durable after interruption, and replaying the same input order converges. A batch is a sync group with individual frames.
- A process crash can leave unsynced data visible in the kernel cache. Fault injection uses SIGKILL and preserves the filesystem during restart. The tests cover process failure, not a physical power interruption or storage-device behavior.
- The checksum detects accidental corruption. Disk contents are assumed to be governed by the engine and trusted operators. The directory lock coordinates cooperating processes on a local Linux filesystem.
