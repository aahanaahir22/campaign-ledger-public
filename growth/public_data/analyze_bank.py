"""Reproduce aggregate-only observational marketing report from licensed UCI archive."""
import argparse, csv, collections, hashlib, io, json, zipfile
from pathlib import Path

SOURCE = "https://archive.ics.uci.edu/static/public/222/bank+marketing.zip"
def analyze(archive):
    raw = Path(archive).read_bytes()
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        with zipfile.ZipFile(io.BytesIO(outer.read("bank.zip"))) as inner:
            csv_bytes = inner.read("bank-full.csv")
    counts = collections.defaultdict(lambda: [0, 0, 0])
    total = [0, 0, 0]
    for row in csv.DictReader(io.StringIO(csv_bytes.decode("utf-8")), delimiter=";"):
        if row["y"] not in ["yes", "no"] or int(row["campaign"]) < 1:
            raise ValueError("Unexpected source row")
        n, y = int(row["campaign"]), int(row["y"]=="yes")
        key = row["contact"]
        for x in (counts[key], total):
            x[0] += 1
            x[1] += y
            x[2] += n
    assert total[0] == sum(v[0] for v in counts.values()) == 45211
    def record(k, v):
        return dict(channel=k, records=v[0], subscriptions=v[1], reported_contacts=v[2],
                    subscription_rate=v[1]/v[0])
    return dict(dataset="UCI Bank Marketing — bank-full.csv",source=SOURCE,
      citation="Moro, S., Rita, P., & Cortez, P. (2014). Bank Marketing [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5K306.",
      license="CC BY 4.0", license_url="https://creativecommons.org/licenses/by/4.0/",
      source_sha256=hashlib.sha256(raw).hexdigest(), csv_sha256=hashlib.sha256(csv_bytes).hexdigest(),
      methodology="Aggregate source records by recorded last-contact channel; count yes outcomes and sum recorded campaign contact counts. The recorded channel does not necessarily describe all contacts. This is observational data, not randomized or unique-client attribution. No costs or causal lift are present.",
      total=record("All", total), channels=[record(k, v) for k,v in sorted(counts.items())])
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("archive");p.add_argument("output");a=p.parse_args()
    Path(a.output).write_text(json.dumps(analyze(a.archive),indent=2)+"\n")
