"""Calculate campaign totals independently from raw input using DuckDB."""

import argparse
import json
from pathlib import Path

import duckdb

FIELDS = {"event_id", "campaign_id", "event_type", "event_time_ms"}
TYPES = {"impression", "click", "conversion"}


def object_with_unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def validated_rows(paths):
    ordinal = 0
    for path in paths:
        with path.open("rb") as source:
            for raw in source:
                ordinal += 1
                raw = raw.removesuffix(b"\n")
                if len(raw) > 65_536 or b"\x00" in raw:
                    continue
                try:
                    event = json.loads(raw.decode("utf-8"), object_pairs_hook=object_with_unique_keys)
                    if not isinstance(event, dict) or event.keys() != FIELDS:
                        continue
                    event_id, campaign, kind, time = (
                        event["event_id"], event["campaign_id"], event["event_type"], event["event_time_ms"])
                    if not all(isinstance(value, str) and 1 <= len(value.encode("utf-8")) <= 256
                               for value in (event_id, campaign)):
                        continue
                    if not isinstance(kind, str) or kind not in TYPES:
                        continue
                    if type(time) is not int or not -(1 << 63) + 60_000 <= time <= (1 << 63) - 1 - 60_000:
                        continue
                except (ValueError, RecursionError):
                    continue
                yield {"ordinal": ordinal, "event_id": event_id, "campaign_id": campaign,
                       "event_type": kind, "event_time_ms": time}


def calculate(paths, requests, work_dir):
    validated = work_dir / "oracle-validated.ndjson"
    with validated.open("w", encoding="utf-8") as output:
        for row in validated_rows(paths):
            output.write(json.dumps(row) + "\n")
    connection = duckdb.connect()
    try:
        connection.execute("""
            CREATE TABLE events AS
            SELECT event_id, campaign_id, event_type, event_time_ms
            FROM read_json(?, format = 'newline_delimited', columns = {
                ordinal: 'BIGINT', event_id: 'VARCHAR', campaign_id: 'VARCHAR',
                event_type: 'VARCHAR', event_time_ms: 'BIGINT'
            })
            QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY ordinal) = 1
        """, [str(validated)])
        connection.execute("CREATE TABLE queries (ordinal BIGINT, campaign VARCHAR, lower_ms BIGINT, upper_ms BIGINT)")
        if requests:
            connection.executemany("INSERT INTO queries VALUES (?, ?, ?, ?)",
                                   [(ordinal, *request) for ordinal, request in enumerate(requests)])
        rows = connection.execute("""
            SELECT
                count(*) FILTER (WHERE event_type = 'impression') AS impressions,
                count(*) FILTER (WHERE event_type = 'click') AS clicks,
                count(*) FILTER (WHERE event_type = 'conversion') AS conversions
            FROM queries LEFT JOIN events
              ON events.campaign_id = queries.campaign
             AND events.event_time_ms >= queries.lower_ms
             AND events.event_time_ms < queries.upper_ms
            GROUP BY queries.ordinal
            ORDER BY queries.ordinal
        """).fetchall()
        return [{"impressions": impressions, "clicks": clicks, "conversions": conversions,
                 "ctr": clicks / impressions if impressions else None}
                for impressions, clicks, conversions in rows]
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queries", type=Path)
    parser.add_argument("events", type=Path, nargs="+")
    args = parser.parse_args()
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as temporary:
        requests = [json.loads(line) for line in args.queries.read_text().splitlines()]
        for result in calculate(args.events, requests, Path(temporary)):
            print(json.dumps(result))


if __name__ == "__main__":
    main()
