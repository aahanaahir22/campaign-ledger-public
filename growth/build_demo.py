"""Build a public, aggregate-only evidence replay from actual local executions."""
import argparse
import csv
import datetime as dt
import gzip
import json
import shutil
import tempfile
from pathlib import Path

from ledger_growth import ROOT, canonical, evaluate, import_snapshot, record_review
from generate import generate

BRIEF = ROOT / "experiments/search-headline/brief.json"


def correction(source, output):
    """Simulated late correction: some treatment bookings were canceled."""
    shutil.copytree(source, output)
    with gzip.open(output / "assignments.csv.gz", "rt", newline="") as f:
        treatment = {r["user_id"] for r in csv.DictReader(f) if r["arm"] == "Treatment"}
    old = output / "bookings.csv.gz"
    with gzip.open(old, "rt", newline="") as f:
        reader = csv.DictReader(f)
        with (output / "bookings.csv").open("w", newline="") as dst:
            writer = csv.DictWriter(dst, fieldnames=reader.fieldnames)
            writer.writeheader()
            for i, r in enumerate(reader):
                if r["user_id"] in treatment and i % 3 == 0 and not r["canceled_at"]:
                    r["canceled_at"] = str(dt.datetime.fromisoformat(r["booked_at"]) + dt.timedelta(days=1))
                writer.writerow(r)
    old.unlink()


def build(binary, output):
    output.mkdir(exist_ok=True, parents=True)
    cases = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for scenario in ("rollout", "inconclusive", "imbalance", "corrected"):
            source = root / scenario
            if scenario == "corrected":
                correction(root / "rollout", source)
            else:
                generate(source, scenario)
            workspace = root / "review-workspace" if scenario in ("rollout", "corrected") else root / f"work-{scenario}"
            snapshot, _ = import_snapshot(source, BRIEF, workspace)
            report = evaluate(snapshot, binary, workspace)
            # Public bundle contains aggregate data only. Checksum remains verifiable.
            cases.append({"key": scenario, "report": report})
            (output / f"report-{scenario}.json").write_bytes(canonical(report) + b"\n")
            if scenario == "rollout":
                first_id = report["report_id"]
                record_review(workspace, first_id, "Analyst (demo)", "submit")
                record_review(workspace, first_id, "Reviewer (demo)", "approve")
            if scenario == "corrected":
                try:
                    record_review(workspace, first_id, "Reviewer (demo)", "approve")
                except ValueError as exc:
                    if "stale report" not in str(exc):
                        raise
                    cases[-1]["stale_review_blocked"] = True
                else:
                    raise RuntimeError("stale review was incorrectly accepted")
                cases[-1]["supersedes"] = first_id
            print(scenario, report["decision"]["decision"], report["evidence"]["accepted"],
                  report["evidence"]["reconciled_windows"], flush=True)
    for path in (ROOT / "growth/site").iterdir():
        if path.is_file():
            shutil.copy2(path, output / path.name)
    (output / "data.json").write_bytes(canonical({"schema": 1, "cases": cases}) + b"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.binary.resolve(), args.output)
