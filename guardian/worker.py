"""Periodic automation client. This process only receives the automation token."""

import argparse
import json
import logging
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from opentelemetry import propagate, trace

from guardian import telemetry


def tick(url, token):
    for action in ("monitor", "train"):
        with telemetry.TRACER.start_as_current_span("automation." + action, kind=trace.SpanKind.CLIENT):
            headers = {"Authorization": "Bearer " + token}
            propagate.inject(headers)
            request = Request(f"{url.rstrip('/')}/v1/automation/{action}", method="POST", headers=headers)
            with urlopen(request, timeout=300) as response:
                result = json.load(response)
        case = result.get("case")
        if case:
            logging.info("%s case=%s status=%s", action, case["id"], case["status"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "once", "bootstrap"], nargs="?", default="run")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.command == "bootstrap":
        from guardian.service import Service

        print(json.dumps(Service().bootstrap(), indent=2))
        return
    url = os.getenv("GUARDIAN_API_URL", "http://127.0.0.1:8000")
    token = os.environ["AUTOMATION_TOKEN"]
    interval = max(1, int(os.getenv("WORKER_INTERVAL_SECONDS", "60")))
    telemetry.configure()
    while True:
        try:
            tick(url, token)
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            if args.command == "once":
                raise
            logging.exception("Automation cycle failed")
        if args.command == "once":
            return
        time.sleep(interval)


if __name__ == "__main__":
    main()
