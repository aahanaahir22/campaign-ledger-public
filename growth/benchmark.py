"""Measure the full four-scenario build; not an HTTP latency benchmark."""
import argparse
import json
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    clock = time.perf_counter()
    subprocess.run([sys.executable, str(Path(__file__).with_name("build_demo.py")),
                    "--binary", str(args.binary.resolve()), "--output", str(args.output)], check=True)
    value = {"elapsed_seconds": time.perf_counter() - clock,
             "child_max_rss_kib_linux": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
             "platform": platform.platform(), "python": platform.python_version()}
    args.results.write_text(json.dumps(value, indent=2) + "\n")
    print(json.dumps(value, indent=2))
