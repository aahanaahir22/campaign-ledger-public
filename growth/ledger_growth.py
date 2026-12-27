"""Versioned experiment evidence and real C++ ledger reconciliation.

Local operator workflow. Source snapshots and row-level records never belong
in the public artifact. The public demo is an aggregate evidence replay.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
import math
import os
import signal
import errno
import fcntl
from contextlib import contextmanager
import sys
import tempfile
from collections import Counter
from pathlib import Path
from statistics import NormalDist

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments/search-headline"))
sys.path.insert(0, str(ROOT / "scripts"))
from analyze import run as legacy_run, wilson  # noqa: E402
from generate import HEADERS  # noqa: E402
from http_client import Server, query  # noqa: E402

SCHEMA = 1
MAX_BYTES = 128 * 1024 * 1024
METRICS = ("impressions", "clicks", "conversions")
KINDS = {"impression": "impressions", "click": "clicks", "conversion": "conversions"}
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str,
                      allow_nan=False).encode("utf-8")


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def save_json(path, obj):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(canonical(obj) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text())


def load_protocol(path):
    p = read_json(path)
    for key in ("campaign", "control", "treatment", "hypothesis", "assignment_unit", "provenance"):
        if not isinstance(p.get(key), str) or not p[key].strip():
            raise ValueError(f"missing protocol field {key}")
    for key in ("treatment_share", "baseline_booking_rate", "minimum_detectable_lift",
                "alpha", "power", "srm_alpha", "cancellation_guardrail_pp"):
        value = p.get(key)
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError(f"invalid protocol {key}")
    if not (0 < p["treatment_share"] < 1 and 0 < p["baseline_booking_rate"] < 1
            and 0 < p["minimum_detectable_lift"] < 1 - p["baseline_booking_rate"]
            and 0 < p["alpha"] < 1 and .5 < p["power"] < 1 and 0 < p["srm_alpha"] < 1
            and 0 <= p["cancellation_guardrail_pp"] <= 100):
        raise ValueError("protocol probability or guardrail out of bounds")
    # Restrict extreme values before normal quantiles or arithmetic become unstable.
    for key in ("treatment_share", "baseline_booking_rate", "alpha", "srm_alpha"):
        if not 1e-6 <= p[key] <= 1 - 1e-6:
            raise ValueError(f"unsupported extreme probability: {key}")
    if p["power"] > 1 - 1e-6 or p["minimum_detectable_lift"] < 1e-6:
        raise ValueError("unsupported extreme power or minimum detectable lift")
    start, end, as_of = [dt.date.fromisoformat(p[key]) for key in ("start", "end", "as_of")]
    if not start <= end or as_of < start:
        raise ValueError("invalid protocol date range")
    for key in ("booking_days", "cancellation_days"):
        if type(p.get(key)) is not int or not 0 <= p[key] <= 365 or (key == "booking_days" and not p[key]):
            raise ValueError(f"invalid {key}")
    if p.get("timezone") != "UTC" or p.get("currency") != "USD":
        raise ValueError("v2 supports normalized UTC / USD only")
    return p


def timestamp(value):
    # The source contract uses explicit UTC or naive timestamps documented as UTC.
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None and parsed.utcoffset() != dt.timedelta(0):
        raise ValueError("timestamps must be normalized to UTC upstream")
    return parsed.replace(tzinfo=dt.timezone.utc)


def rows(path, table):
    with Path(path).open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != HEADERS[table].split():
            raise ValueError(f"{table}: invalid columns")
        for i, row in enumerate(reader, 2):
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"{table} row {i}: invalid column count")
            required = [v for k, v in row.items() if k != "canceled_at"]
            if any(not v.strip() for v in required):
                raise ValueError(f"{table} row {i}: empty required field")
            for key in ("assigned_at", "event_at", "booked_at", "canceled_at"):
                if row.get(key):
                    timestamp(row[key])
            if table == "spend":
                dt.date.fromisoformat(row["day"])
                if not row["spend_cents"].isascii() or not row["spend_cents"].isdigit():
                    raise ValueError(f"spend row {i}: expected nonnegative integer USD cents")
            yield row


def import_snapshot(source, protocol_path, workspace):
    """Validate full input before atomically publishing content-addressed files."""
    source, workspace = Path(source), Path(workspace)
    protocol = load_protocol(protocol_path)
    workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
    snapshots = workspace / "snapshots"
    snapshots.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=snapshots) as temp:
        stage = Path(temp)
        manifest = {}
        for table in HEADERS:
            plain = source / f"{table}.csv"
            compressed = source / f"{table}.csv.gz"
            if plain.exists() == compressed.exists():
                raise ValueError(f"provide exactly one CSV or CSV.GZ for {table}")
            path = plain if plain.exists() else compressed
            target = stage / f"{table}.csv"
            opener = gzip.open if path == compressed else open
            sha, size = hashlib.sha256(), 0
            with opener(path, "rb") as src, target.open("wb") as dst:
                while chunk := src.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError(f"{table}: decompressed file exceeds limit")
                    sha.update(chunk)
                    dst.write(chunk)
            count = sum(1 for _ in rows(target, table))
            manifest[table] = {"sha256": sha.hexdigest(), "bytes": size, "rows": count}
        # Existing DuckDB constraints verify grain, keys, timestamps and spend reconciliation.
        result = legacy_run(stage, protocol)
        content = {"schema": SCHEMA, "protocol": protocol, "sources": manifest}
        snapshot = digest(content)
        save_json(stage / "manifest.json", {**content, "snapshot_id": snapshot})
        final = snapshots / snapshot
        if final.exists():
            verify_snapshot(final)
        else:
            # Same-filesystem atomic rename: a failed validation never publishes a snapshot.
            try:
                os.rename(stage, final)
            except OSError as exc:
                if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                    raise
                verify_snapshot(final)
        return final, result


def verify_snapshot(path):
    path = Path(path)
    manifest = read_json(path / "manifest.json")
    body = {k: v for k, v in manifest.items() if k != "snapshot_id"}
    if digest(body) != manifest["snapshot_id"] or path.name != manifest["snapshot_id"]:
        raise ValueError("snapshot manifest mismatch")
    if set(manifest["sources"]) != set(HEADERS):
        raise ValueError("snapshot sources mismatch")
    for table, metadata in manifest["sources"].items():
        file = path / f"{table}.csv"
        with file.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        if sha != metadata["sha256"] or file.stat().st_size != metadata["bytes"]:
            raise ValueError(f"snapshot source changed: {table}")
    return manifest


def planned_sizes(p):
    # Normal approximation for fixed unequal allocation, using the same
    # pooled-null and unpooled-alternative variance as the historical plan.
    r = p["treatment_share"] / (1 - p["treatment_share"])
    p0 = p["baseline_booking_rate"]
    p1 = p0 + p["minimum_detectable_lift"]
    pooled = (p0 + r * p1) / (1 + r)
    z1 = NormalDist().inv_cdf(1 - p["alpha"] / 2)
    z2 = NormalDist().inv_cdf(p["power"])
    n = ((z1 * math.sqrt(pooled * (1 - pooled) * (1 + 1 / r)) +
          z2 * math.sqrt(p0 * (1 - p0) + p1 * (1 - p1) / r)) / (p1 - p0)) ** 2
    return {"Control": math.ceil(n), "Treatment": math.ceil(n * r)}


def split_check(a, b, p):
    n = a + b
    if not n:
        return None, "unavailable"
    expected = n * p
    if min(expected, n - expected) >= 5:
        return math.erfc(math.sqrt((b - expected) ** 2 *
                                   (1 / expected + 1 / (n - expected)) / 2)), "Pearson chi-square"
    if n <= 1000:
        # Exact two-sided probability-ordering binomial test.
        logs = [math.lgamma(n+1)-math.lgamma(k+1)-math.lgamma(n-k+1)
                + k*math.log(p)+(n-k)*math.log1p(-p) for k in range(n+1)]
        observed = logs[b]
        return min(1., sum(math.exp(v) for v in logs if v <= observed+1e-12)), "exact binomial"
    return None, "insufficient expected counts"


def make_decision(result, p, reconciled):
    c, t = (result["summary"][k] for k in ("Control", "Treatment"))
    targets = planned_sizes(p)
    srm_p, method = split_check(c["assigned"], t["assigned"], p["treatment_share"])
    interval, lift = None, None
    if c["mature"] and t["mature"]:
        c_rate = c["bookers"] / c["mature"]
        t_rate = t["bookers"] / t["mature"]
        lift = t_rate - c_rate
        l0, u0 = wilson(c["bookers"], c["mature"], p["alpha"])
        l1, u1 = wilson(t["bookers"], t["mature"], p["alpha"])
        interval = [lift-math.hypot(t_rate-l1, u0-c_rate), lift+math.hypot(u1-t_rate, c_rate-l0)]
    cancellation_delta = (t["cancellations"]/t["bookings"] - c["cancellations"]/c["bookings"]
                          if t["bookings"] and c["bookings"] else None)
    complete = (dt.date.fromisoformat(p["as_of"]) >= dt.date.fromisoformat(p["end"]) +
                dt.timedelta(days=p["booking_days"]+p["cancellation_days"]))
    gates = [
        ("ledger_reconciled", bool(reconciled)),
        ("assignment_balance", srm_p is not None and srm_p >= p["srm_alpha"]),
        ("follow_up_complete", complete and c["assigned"] == c["mature"] and t["assigned"] == t["mature"]),
        ("planned_sample", all(x["mature"] >= targets[arm] for arm, x in (("Control", c), ("Treatment", t)))),
        ("positive_interval", interval is not None and interval[0] > 0),
        # Conservative v2 policy: lower interval bound (not just observed estimate)
        # must exceed predeclared practical threshold. Historical v1 is unchanged.
        ("practical_lower_bound", interval is not None and interval[0] >= p["minimum_detectable_lift"]),
        ("cancellation_point_guardrail", cancellation_delta is not None
         and cancellation_delta * 100 <= p["cancellation_guardrail_pp"])]
    checks = dict(gates)
    if not reconciled or not checks["assignment_balance"]:
        decision = "Investigate data quality"
    elif not checks["follow_up_complete"] or not checks["planned_sample"]:
        decision = "Continue collecting data"
    elif not checks["positive_interval"]:
        decision = "Keep control" if interval and interval[1] < 0 else "Inconclusive"
    elif not checks["practical_lower_bound"]:
        decision = "Commercial lift not established"
    elif not checks["cancellation_point_guardrail"]:
        decision = "Review cancellation guardrail"
    else:
        decision = "Stage rollout"
    return {"policy_version": "2.0", "decision": decision, "gates": checks, "planned": targets,
            "lift": lift, "interval": interval, "srm_p": srm_p, "srm_method": method,
            "cancellation_delta": cancellation_delta,
            "guardrail_limit": "Booking-level point estimate, not confirmatory noninferiority inference.",
            "next_step": {"Stage rollout": "Review with stakeholders; monitor CPA and cancellations.",
                          "Investigate data quality": "Check enrollment and source-to-ledger reconciliation.",
                          "Continue collecting data": "Wait until predefined enrollment and follow-up complete.",
                          "Keep control": "Keep control; investigate meaningful negative lift.",
                          "Inconclusive": "Keep control; uncertainty includes zero.",
                          "Commercial lift not established": "Review economics; practical threshold not established.",
                          "Review cancellation guardrail": "Investigate cancellations before rollout."}[decision]}


def projection(snapshot, cutoff):
    """Map ad events and gross booking placements to the v1 four-field contract."""
    users = {r["user_id"]: r["arm"] for r in rows(snapshot / "assignments.csv", "assignments")}
    for table, id_col, date_col in (("events", "event_id", "event_at"),
                                    ("bookings", "booking_id", "booked_at")):
        for row in rows(snapshot / f"{table}.csv", table):
            moment = timestamp(row[date_col])
            if moment.date() > cutoff:
                continue
            yield {"event_id": table + "-" + hashlib.sha256(row[id_col].encode()).hexdigest(),
                   "campaign_id": users[row["user_id"]],
                   "event_type": row["event_type"] if table == "events" else "conversion",
                   "event_time_ms": (moment-EPOCH)//dt.timedelta(milliseconds=1)}


def query_reference(snapshot, cutoff):
    # Independent raw-source SQL, not the projection or the legacy analytics query.
    db = duckdb.connect()
    try:
        db.execute("SET TimeZone='UTC'")
        for name in ("assignments", "events", "bookings"):
            db.execute(f"CREATE TABLE {name} AS SELECT * FROM read_csv(?, all_varchar=true, header=true)",
                       [str(snapshot / f"{name}.csv")])
        agg = db.execute("""
            WITH records AS (
             SELECT DISTINCT e.event_id, a.arm, e.event_type AS kind, CAST(e.event_at AS TIMESTAMPTZ) AS event_at
             FROM events e JOIN assignments a USING(user_id)
             UNION ALL
             SELECT b.booking_id, a.arm, 'conversion', CAST(b.booked_at AS TIMESTAMPTZ)
             FROM bookings b JOIN assignments a USING(user_id)
            )
            SELECT arm, CAST(event_at AS DATE) AS day,
             COUNT(*) FILTER (WHERE kind='impression'), COUNT(*) FILTER (WHERE kind='click'),
             COUNT(*) FILTER (WHERE kind='conversion')
            FROM records WHERE CAST(event_at AS DATE)<=? GROUP BY ALL ORDER BY arm, day
        """, [cutoff]).fetchall()
        return agg
    finally:
        db.close()


def reconcile(snapshot, binary, work):
    manifest = verify_snapshot(snapshot)
    cutoff = dt.date.fromisoformat(manifest["protocol"]["as_of"])
    expected = query_reference(snapshot, cutoff)
    # Dedicated disposable process/store: no production operations.
    store = work / "ledger"
    events = list(projection(snapshot, cutoff))
    batches = [b"\n".join(canonical(x) for x in events[i:i+500]) + b"\n"
               for i in range(0, len(events), 500)]
    metrics = Counter()

    def ingest(server, batch, counts):
        status, response = server.ingest(batch)
        if status != 200 or response["outcome"] != "committed":
            raise RuntimeError(f"ledger batch failed: {status}")
        if response["invalid"] or response["conflicting"]:
            raise ValueError("ledger projection rejected")
        counts.update({k: response[k] for k in ("accepted", "duplicate", "conflicting", "invalid")})

    with Server(str(binary), store, work / "initial.log") as app:
        for batch in batches:
            ingest(app, batch, metrics)
        # Kill after acknowledged ingest; recovery is performed by the same real binary.
        app.child.kill()
        if app.child.wait(timeout=15) != -signal.SIGKILL:
            raise RuntimeError("expected controlled process kill")
    replay = Counter()
    windows = []
    with Server(str(binary), store, work / "recovered.log") as app:
        for batch in batches:
            ingest(app, batch, replay)
        if replay["accepted"]:
            raise ValueError("duplicate replay admitted new events")
        for arm, day, *counts in expected:
            start = int((dt.datetime.combine(day, dt.time(), tzinfo=dt.timezone.utc)-EPOCH).total_seconds()*1000)
            status, actual = query(app.port, arm, start, start+86_400_000)
            ref = dict(zip(METRICS, counts))
            if status != 200 or any(actual.get(key) != value for key, value in ref.items()):
                raise ValueError(f"ledger mismatch for {arm} {day}")
            windows.append({"arm": arm, "day": str(day), "ledger": {key: actual[key] for key in METRICS},
                            "reference": ref})
    total = {key: sum(w["ledger"][key] for w in windows) for key in METRICS}
    if sum(total.values()) != metrics["accepted"]:
        raise ValueError("accepted ledger counts do not reconcile with raw source")
    return {"mode": "actual local HTTP process / recorded recovery",
            "interpretation": "conversion means gross booking placement, not confirmed booker",
            "submitted": len(events), "accepted": metrics["accepted"],
            "duplicate_input": metrics["duplicate"], "replay_duplicates": replay["duplicate"],
            "replay_accepted": replay["accepted"], "reconciled_windows": len(windows),
            "process_kills": 1, "totals": total, "windows": windows}


@contextmanager
def workspace_lock(workspace):
    with (Path(workspace) / ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def evaluate(snapshot, binary, workspace):
    snapshot, workspace = Path(snapshot), Path(workspace)
    manifest = verify_snapshot(snapshot)
    protocol = manifest["protocol"]
    result = legacy_run(snapshot, protocol)
    with tempfile.TemporaryDirectory() as temp:
        evidence = reconcile(snapshot, Path(binary).resolve(), Path(temp))
    # Check two independently computed ad totals in addition to all engine windows.
    media = result["media_daily"]
    for key in ("impressions", "clicks"):
        col = media["columns"].index(key)
        if sum(r[col] for r in media["rows"]) != evidence["totals"][key]:
            raise ValueError(f"analysis disagrees with reconciled {key}")
    decisions = make_decision(result, protocol, True)
    report = {"schema": SCHEMA, "snapshot_id": manifest["snapshot_id"],
              "protocol_hash": digest(protocol), "protocol": protocol,
              "sources": manifest["sources"], "analytics": result["summary"],
              "cohort": result["cohort_daily"], "media": result["media_daily"],
              "evidence": evidence, "decision": decisions}
    report["report_id"] = digest(report)
    reports = workspace / "reports"
    reports.mkdir(exist_ok=True, mode=0o700)
    with workspace_lock(workspace):
        save_json(reports / f"{report['report_id']}.json", report)
        save_json(workspace / "current.json", {"report_id": report["report_id"]})
    return report


def verify_report(path):
    report = read_json(path)
    if digest({k: v for k, v in report.items() if k != "report_id"}) != report["report_id"]:
        raise ValueError("report checksum mismatch")
    return report


def record_review(workspace, report_id, actor, action):
    # Local operator mode only; role labels are NOT proof of user identity.
    workspace = Path(workspace)
    if len(report_id) != 64 or any(c not in "0123456789abcdef" for c in report_id):
        raise ValueError("invalid report ID")
    if not actor.strip() or len(actor) > 100 or action not in {"submit", "approve", "request-changes"}:
        raise ValueError("invalid review")
    with workspace_lock(workspace):
        return _record_review(workspace, report_id, actor, action)


def _record_review(workspace, report_id, actor, action):
    if read_json(workspace / "current.json")["report_id"] != report_id:
        raise ValueError("stale report cannot be reviewed")
    report = verify_report(workspace / "reports" / f"{report_id}.json")
    review_path = workspace / "reviews"
    review_path.mkdir(exist_ok=True, mode=0o700)
    path = review_path / f"{report_id}.json"
    history = read_json(path) if path.exists() else []
    if action == "submit":
        if history:
            raise ValueError("report already submitted")
    elif not history or history[-1]["action"] != "submit" or actor == history[0]["actor"]:
        raise ValueError("review needs a submitted revision and a distinct operator label")
    entry = {"action": action, "actor": actor, "report_id": report["report_id"],
             "at": dt.datetime.now(dt.timezone.utc).isoformat()}
    save_json(path, [*history, entry])
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cli = parser.add_subparsers(dest="command", required=True)
    load = cli.add_parser("evaluate", help="import validated CSV snapshot and reconcile real C++ service")
    load.add_argument("source", type=Path)
    load.add_argument("--protocol", type=Path, required=True)
    load.add_argument("--workspace", type=Path, required=True)
    load.add_argument("--binary", type=Path, required=True)
    review = cli.add_parser("review", help="record an operator review of the current report")
    review.add_argument("--workspace", type=Path, required=True)
    review.add_argument("--report-id", required=True)
    review.add_argument("--actor", required=True)
    review.add_argument("--action", choices=("submit", "approve", "request-changes"), required=True)
    args = parser.parse_args()
    try:
        if args.command == "evaluate":
            snap, _ = import_snapshot(args.source, args.protocol, args.workspace)
            report = evaluate(snap, args.binary, args.workspace)
            print(json.dumps({"snapshot_id": snap.name, "report_id": report["report_id"],
                              "decision": report["decision"]["decision"],
                              "accepted": report["evidence"]["accepted"],
                              "windows": report["evidence"]["reconciled_windows"]}, indent=2))
        else:
            print(json.dumps(record_review(args.workspace, args.report_id, args.actor, args.action), indent=2))
    except (OSError, ValueError, RuntimeError, duckdb.Error) as exc:
        parser.exit(1, f"Growth workflow failed: {exc}\n")


if __name__ == "__main__":
    main()
