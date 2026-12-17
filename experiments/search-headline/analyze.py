"""Compare randomized search ad variants using DuckDB and Python."""
import argparse
import csv
import gzip
import json
import math
from datetime import date, timedelta
from pathlib import Path
from statistics import NormalDist

import duckdb

ROOT = Path(__file__).resolve().parent
TYPES = {
    "assignments": "user_id VARCHAR, arm VARCHAR, assigned_at TIMESTAMP, market VARCHAR, device VARCHAR",
    "events": "event_id VARCHAR, user_id VARCHAR, event_type VARCHAR, event_at TIMESTAMP",
    "bookings": "booking_id VARCHAR, user_id VARCHAR, booked_at TIMESTAMP, canceled_at TIMESTAMP",
    "spend": "day DATE, arm VARCHAR, market VARCHAR, device VARCHAR, spend_cents BIGINT",
}
CHECKS = {
    "Invalid or duplicate user assignment": """
        SELECT user_id FROM assignments GROUP BY user_id HAVING count(*) <> 1
        UNION ALL
        SELECT user_id FROM assignments, settings WHERE user_id IS NULL OR arm IS NULL
          OR arm NOT IN ('Control','Treatment') OR market IS NULL OR device IS NULL
          OR assigned_at IS NULL OR CAST(assigned_at AS DATE) NOT BETWEEN start_day AND end_day
        """,
    "Conflicting event or invalid event reference": """
        SELECT event_id FROM events GROUP BY event_id
        HAVING count(DISTINCT (user_id, event_type, event_at)) > 1
        UNION ALL
        SELECT event_id FROM events e LEFT JOIN assignments a USING(user_id)
        WHERE event_id IS NULL OR a.user_id IS NULL OR event_type IS NULL
          OR event_type NOT IN ('impression','click') OR event_at IS NULL OR event_at < assigned_at
        """,
    "Invalid or duplicate booking": """
        SELECT booking_id FROM bookings GROUP BY booking_id HAVING count(*) <> 1
        UNION ALL
        SELECT booking_id FROM bookings b LEFT JOIN assignments a USING(user_id)
        WHERE booking_id IS NULL OR a.user_id IS NULL OR booked_at IS NULL
          OR booked_at < assigned_at OR canceled_at < booked_at
        """,
    "Invalid or duplicate spend key": """
        SELECT arm FROM spend GROUP BY day, arm, market, device HAVING count(*) <> 1
        UNION ALL
        SELECT arm FROM spend WHERE day IS NULL OR arm IS NULL OR arm NOT IN ('Control','Treatment')
          OR market IS NULL OR device IS NULL OR spend_cents IS NULL OR spend_cents < 0
        """,
}


def sample_size(baseline, lift, alpha, power):
    p1 = baseline + lift
    average = (baseline + p1) / 2
    z_alpha = NormalDist().inv_cdf(1 - alpha / 2)
    z_power = NormalDist().inv_cdf(power)
    numerator = z_alpha * math.sqrt(2 * average * (1 - average))
    numerator += z_power * math.sqrt(baseline * (1 - baseline) + p1 * (1 - p1))
    return math.ceil((numerator / lift) ** 2)


def wilson(success, size, alpha):
    proportion = success / size
    z = NormalDist().inv_cdf(1 - alpha / 2)
    denominator = 1 + z * z / size
    middle = (proportion + z * z / (2 * size)) / denominator
    width = z * math.sqrt(proportion * (1 - proportion) / size + z * z / (4 * size**2)) / denominator
    return middle - width, middle + width


def compare(control, treatment, brief, complete):
    n0, n1 = control["mature"], treatment["mature"]
    s0, s1 = control["bookers"], treatment["bookers"]
    a0, a1 = control["assigned"], treatment["assigned"]
    assigned = a0 + a1
    expected = assigned * brief["treatment_share"]
    chi_squared = (a1 - expected) ** 2 * (1 / expected + 1 / (assigned - expected)) if assigned else None
    srm = math.erfc(math.sqrt(chi_squared / 2)) if chi_squared is not None and min(expected, assigned - expected) >= 5 else None
    target = sample_size(brief["baseline_booking_rate"], brief["minimum_detectable_lift"], brief["alpha"], brief["power"])
    result = {"decision": "Continue collecting data", "srm_p": srm, "target_per_arm": target,
              "lift": None, "relative_lift": None, "interval": None}
    if n0 and n1:
        p0, p1 = s0 / n0, s1 / n1
        delta = p1 - p0
        l0, u0 = wilson(s0, n0, brief["alpha"])
        l1, u1 = wilson(s1, n1, brief["alpha"])
        interval = (delta - math.hypot(p1 - l1, u0 - p0), delta + math.hypot(u1 - p1, p0 - l0))
        result.update(lift=delta, relative_lift=delta / p0 if p0 else None, interval=interval)

    if srm is not None and srm < brief["srm_alpha"]:
        result["decision"] = "Investigate assignment imbalance"
    elif complete and srm is not None and min(n0, n1) >= target and result["interval"]:
        lower, upper = result["interval"]
        if upper < 0:
            result["decision"] = "Keep control"
        elif lower <= 0 or result["lift"] < brief["minimum_detectable_lift"]:
            result["decision"] = "Inconclusive"
        elif not control["bookings"] or not treatment["bookings"]:
            result["decision"] = "Review cancellation guardrail"
        else:
            increase = treatment["cancellations"] / treatment["bookings"] - control["cancellations"] / control["bookings"]
            result["decision"] = ("Rollout candidate" if 100 * increase <= brief["cancellation_guardrail_pp"]
                                  else "Review cancellation guardrail")
    return result


def run(source, brief):
    connection = duckdb.connect()
    try:
        connection.execute("SET TimeZone = 'UTC'")
        connection.execute("CREATE TEMP TABLE settings AS SELECT ?::DATE AS start_day, ?::DATE AS end_day, "
                           "?::DATE AS as_of, ?::INTEGER AS booking_days, ?::INTEGER AS cancellation_days",
                           [brief[key] for key in ("start", "end", "as_of", "booking_days", "cancellation_days")])
        for name, columns in TYPES.items():
            connection.execute(f"CREATE TEMP TABLE {name} ({columns})")
            path = source / f"{name}.csv"
            if not path.exists():
                path = path.with_suffix(".csv.gz")
            opener = gzip.open if path.suffix == ".gz" else open
            with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
                expected = [column.split()[0] for column in columns.split(", ")]
                if next(csv.reader(handle), None) != expected:
                    raise ValueError(f"{path.name} must have columns {expected}")
            connection.execute(f"COPY {name} FROM ? (HEADER true)", [str(path)])
        for message, query in CHECKS.items():
            if connection.execute(f"SELECT 1 FROM ({query}) LIMIT 1").fetchone():
                raise ValueError(message)
        connection.execute((ROOT / "analysis.sql").read_text())
        input_spend, output_spend = connection.execute("""
            SELECT (SELECT COALESCE(SUM(spend_cents),0) FROM spend, settings WHERE day <= as_of),
                   (SELECT COALESCE(SUM(spend_cents),0) FROM media_daily)
        """).fetchone()
        if input_spend != output_spend:
            raise ValueError("Spend failed reconciliation")
        tables = {}
        for view in ("cohort_daily", "media_daily"):
            cursor = connection.execute(f"SELECT * FROM {view} ORDER BY day, arm, market, device")
            columns = [item[0] for item in cursor.description]
            tables[view] = {"columns": columns, "rows": cursor.fetchall()}
        cutoff = date.fromisoformat(brief["as_of"]) - timedelta(days=brief["booking_days"] + brief["cancellation_days"])
        control, treatment = [dict.fromkeys(("assigned", "mature", "bookers", "bookings", "cancellations"), 0)
                              for _ in range(2)]
        for row in tables["cohort_daily"]["rows"]:
            totals = control if row[1] == "Control" else treatment
            for key, value in zip(totals, row[4:]):
                totals[key] += value
        return {**tables, "summary": {"Control": control, "Treatment": treatment,
                **compare(control, treatment, brief, cutoff >= date.fromisoformat(brief["end"]))}}
    finally:
        connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Input directory containing four CSV or CSV.GZ files")
    parser.add_argument("output", type=Path)
    parser.add_argument("--brief", type=Path, default=ROOT / "brief.json")
    parser.add_argument("--suite", action="store_true", help="Analyze the three generated scenario directories")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Override the reporting cutoff (UTC)")
    args = parser.parse_args()
    brief = json.loads(args.brief.read_text())
    if args.as_of:
        brief["as_of"] = args.as_of.isoformat()
    scenarios = ("rollout", "inconclusive", "imbalance")
    try:
        report = {"brief": brief, "scenarios": {
            name: run(args.source / name, brief) for name in scenarios
        }} if args.suite else {"brief": brief, "scenarios": {"campaign": run(args.source, brief)}}
    except (OSError, ValueError, duckdb.Error) as error:
        parser.exit(1, f"Analysis input error: {error}\n")
    encoded = json.dumps(report, default=str, separators=(",", ":"))
    args.output.write_text(f"window.campaignReport = {encoded};\n" if args.output.suffix == ".js" else encoded + "\n")
