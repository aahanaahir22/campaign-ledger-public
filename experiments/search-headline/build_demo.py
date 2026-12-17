"""Build the static dashboard and both reporting snapshots."""
import argparse
import base64
import gzip
import json
import shutil
from pathlib import Path

from analyze import ROOT, run
from generate import SCENARIOS, generate


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    source = output.parent / "campaign-data"
    for scenario in SCENARIOS:
        generate(source / scenario, scenario)
    protocol = json.loads((ROOT / "brief.json").read_text())
    reports = {}
    for name, cutoff in (("final", protocol["as_of"]), ("interim", "2026-11-15")):
        brief = {**protocol, "as_of": cutoff}
        reports[name] = {"brief": brief, "scenarios": {
            scenario: run(source / scenario, brief) for scenario in SCENARIOS
        }}
    expected = {"rollout": "Rollout candidate", "inconclusive": "Inconclusive",
                "imbalance": "Investigate assignment imbalance"}
    for scenario, verdict in expected.items():
        actual = reports["final"]["scenarios"][scenario]["summary"]["decision"]
        if actual != verdict:
            raise ValueError(f"{scenario}: expected {verdict}, got {actual}")

    for path in (ROOT / "site").iterdir():
        if path.is_file():
            shutil.copy2(path, output / path.name)
    for name in ("brief.json", "analysis.sql", "analyze.py", "generate.py", "readout.md"):
        shutil.copy2(ROOT / name, output / name)
    data = json.dumps(reports, default=str, separators=(",", ":")).encode()
    packed = base64.b64encode(gzip.compress(data, mtime=0)).decode()
    (output / "report.js").write_text(
        f'window.campaignReports = new Response(new Blob([Uint8Array.from(atob("{packed}"),'
        ' char => char.charCodeAt(0))]).stream().pipeThrough(new DecompressionStream("gzip"))).json();\n'
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
