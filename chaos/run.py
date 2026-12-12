"""Invoke the exact same path as the dashboard. Never approve automatically."""
import argparse
import json
import os
from typing import get_args
import httpx
from chaos.driver import Scenario
from common.config import service_headers


def run() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=get_args(Scenario))
    parser.add_argument("--alert", default="Checkout requests are failing")
    args = parser.parse_args()
    url = os.getenv("LAB_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=url, headers=service_headers(url), timeout=540) as client:
        response = client.post("/api/incidents", json={"symptom": args.alert})
        response.raise_for_status()
        key = response.json()["id"]
        print(f"Open http://localhost:8080/#{key}", flush=True)
        result = client.post(f"/api/incidents/{key}/start", json={"scenario": args.scenario})
        result.raise_for_status()
        print(json.dumps(result.json()["snapshot"].get("ranking", {}), indent=2))
        print(result.json()["status"])


if __name__ == "__main__":
    run()
