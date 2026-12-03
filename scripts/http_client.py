"""Shared harness helpers for real HTTP requests to child processes."""

import http.client
import json
import os
import select
import signal
import subprocess
import time
from pathlib import Path
from urllib.parse import quote


def request(port, method, path, body=None, token=None, timeout=8):
    headers = {"Content-Type": "application/x-ndjson"} if body is not None else {}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    with_connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        with_connection.request(method, path, body, headers)
        response = with_connection.getresponse()
        payload = response.read()
        if response.getheader("Content-Type", "").startswith("application/json"):
            payload = json.loads(payload)
        return response.status, payload
    finally:
        with_connection.close()


def query(port, campaign, start, end):
    return request(port, "GET", f"/v1/campaigns/{quote(campaign, safe='')}/metrics?start_ms={start}&end_ms={end}")


def await_condition(predicate, timeout=8):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(0.005)
    raise TimeoutError("condition did not become true")


class Server:
    def __init__(self, binary, data, log, *args, fault=None, hold=None, token=None):
        self.started = time.monotonic_ns()
        self.log = Path(log)
        env = os.environ.copy()
        for key in ("CAMPAIGN_LEDGER_TEST_CRASH", "CAMPAIGN_LEDGER_TEST_HOLD_POINT",
                    "CAMPAIGN_LEDGER_TEST_HOLD_PATH", "CAMPAIGN_LEDGER_WRITE_TOKEN"):
            env.pop(key, None)
        if fault:
            env["CAMPAIGN_LEDGER_TEST_CRASH"] = fault
        if hold:
            env["CAMPAIGN_LEDGER_TEST_HOLD_POINT"], env["CAMPAIGN_LEDGER_TEST_HOLD_PATH"] = map(str, hold)
        if token:
            env["CAMPAIGN_LEDGER_WRITE_TOKEN"] = token
        with self.log.open("w") as output:
            self.child = subprocess.Popen([binary, "--dir", data, "--port", "0", *args],
                                          env=env, text=True, stdout=subprocess.PIPE, stderr=output)
        try:
            if not select.select([self.child.stdout], [], [], 20)[0]:
                raise TimeoutError("listener did not report its port")
            startup = self.child.stdout.readline()
            if not startup:
                raise RuntimeError(self.log.read_text())
            self.port = json.loads(startup)["port"]
            self.child.stdout.close()
            await_condition(lambda: self.call("GET", "/health/live")[0] == 200)
        except BaseException:
            self.child.kill()
            self.child.wait()
            self.child.stdout.close()
            raise

    def call(self, method, path, body=None, token=None):
        return request(self.port, method, path, body, token)

    def ingest(self, body, token=None):
        return self.call("POST", "/v1/events", body, token)

    def checkpoint(self):
        self.child.send_signal(signal.SIGUSR1)

    def metrics(self):
        status, raw = self.call("GET", "/metrics")
        assert status == 200, raw
        return {name: int(value) for name, value in (
            line.decode().rsplit(" ", 1) for line in raw.splitlines() if not line.startswith(b"#"))}

    def stop(self):
        if self.child.poll() is None:
            self.child.terminate()
            try:
                assert self.child.wait(timeout=15) == 0, self.log.read_text()
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
                raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop()
