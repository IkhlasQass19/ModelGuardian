"""Send seeded labeled traffic to a local running ModelGuardian service."""

import argparse
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

from guardian.workload import FEATURES, generate_rows


def call(base, method, path, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(base + path, data=json.dumps(body).encode(), method=method, headers=headers)
    with urlopen(request, timeout=180) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["healthy", "shift", "degraded"])
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--seed", type=int, default=73)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.count <= 2000:
        parser.error("count must be 1 through 2000")
    token = os.getenv("AUTOMATION_TOKEN")
    if not token and Path(".env").is_file():
        for line in Path(".env").read_text().splitlines():
            if line.startswith("AUTOMATION_TOKEN="):
                token = line.partition("=")[2].strip()
                break
    if not token:
        parser.error("AUTOMATION_TOKEN is required for delayed labels")
    base = f"http://127.0.0.1:{args.port}"
    rows = generate_rows(args.count, args.seed, shift=1.2 if args.scenario == "shift" else 0.0)
    hits = {}
    for row in rows:
        result = call(base, "POST", "/v1/predict", {"features": {k: row[k] for k in FEATURES}})
        label = 1 - row["label"] if args.scenario == "degraded" else row["label"]
        call(base, "PUT", f"/v1/predictions/{result['request_id']}/label", {"label": label}, token)
        version = result["version"]
        hits[version] = hits.get(version, 0) + 1
    print(json.dumps({"scenario": args.scenario, "seed": args.seed, "labeled_requests_by_version": hits}))
    for action in ("monitor", "train"):
        result = call(base, "POST", "/v1/automation/" + action, {}, token)
        case = result.get("case")
        print(
            json.dumps(
                {
                    "action": action,
                    "case": case["id"] if case else None,
                    "status": case["status"] if case else None,
                    "reasons": result.get("report", {}).get("reasons", []),
                }
            )
        )


if __name__ == "__main__":
    main()
