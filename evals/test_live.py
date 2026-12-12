"""Run inside the agent container, with the other four services online."""
import os
from datetime import datetime
from time import monotonic
import httpx
import pytest

from agent.db import make_pool
from agent.evidence import intact
from common.config import service_headers

pytestmark = pytest.mark.skipif(os.getenv("LIVE") != "1", reason="Requires the Compose lab")
URL = "http://127.0.0.1:8080"


@pytest.mark.parametrize("scenario,cause,decision", [
    ("pool", "pool_exhaustion", "approve"),
    ("timeout", "downstream_timeout", "reject"),
    ("config", "bad_configuration", "approve"),
])
def test_observed_incident(scenario: str, cause: str, decision: str) -> None:
    with httpx.Client(base_url=URL, headers=service_headers(URL), timeout=75) as client:
        alert = client.post("/api/incidents", json={"symptom": "Checkout requests are failing"})
        alert.raise_for_status()
        key = alert.json()["id"]
        path = f"/api/incidents/{key}"
        start = monotonic()
        result = client.post(path + "/start", json={"scenario": scenario})
        elapsed = monotonic() - start
        assert result.status_code == 200, result.text
        row = result.json()
        assert row["status"] == "review", row
        snap = row["snapshot"]
        assert "report" not in snap
        claim = snap["ranking"]["claims"][0]
        assert claim["cause"] == cause
        assert 5 <= len(snap["calls"]) <= 10
        assert elapsed < float(os.getenv("EVAL_BUDGET_SECONDS", "45"))
        index = {r["id"]: r for r in snap["evidence"]}
        assert {"metric", "postgres", "statements", "runbook", "log"} <= {r["source"] for r in index.values()}
        facts = [index[c] for c in claim["citations"]]
        assert all(intact(r) for r in facts)
        assert {"metric", "log"} <= {r["source"] for r in facts}
        times = [index[c]["at"] for c in snap["timeline"]]
        assert times == sorted(times)
        with make_pool() as pool, pool.connection() as conn:
            for r in facts:
                d = r["data"]
                if r["source"] == "log":
                    stored = conn.execute("""SELECT message,at FROM app_logs
                        WHERE incident_id=%s AND trace_id=%s""", (key, d["trace_id"])).fetchone()
                    assert (stored["message"], stored["at"]) == (d["message"], datetime.fromisoformat(r["at"]))
                elif r["source"] == "deploy":
                    assert conn.execute("SELECT changes FROM deployments WHERE incident_id=%s",
                                        (key,)).fetchone()["changes"] == d["changes"]
                elif r["source"] == "metric":
                    prom = httpx.get(os.environ["PROMETHEUS_URL"].rstrip("/")+"/api/v1/query",
                        params={"query": d["promql"], "time": datetime.fromisoformat(r["at"]).timestamp()})
                    sample = prom.json()["data"]["result"][0]["value"]
                    assert float(sample[1]) == pytest.approx(d["value"])
                elif r["source"] == "postgres":
                    assert d["waiting"] >= 1 and any(s["blockers"] for s in d["sessions"])
        assert client.post(path+"/resume", json={"action":"approve",
            "expected_round":snap["round"]+1}).status_code == 409
        final = client.post(path+"/resume", json={"action":decision,"expected_round":snap["round"]})
        assert final.status_code == 200, final.text
        report = final.json()["snapshot"]["report"]
        assert report["executed"] is False and report["outcome"] == decision
        assert bool(report["steps"]) == (decision == "approve")
        assert client.post(path+"/resume", json={"action":"approve","expected_round":snap["round"]}).status_code == 409
        print(f"{scenario}: {elapsed:.2f}s, {len(snap['calls'])} tool calls, {len(facts)} citations")
