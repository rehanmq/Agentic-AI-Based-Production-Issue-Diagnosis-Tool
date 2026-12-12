"""Independent proof rules for this demo domain. Model confidence cannot bypass them."""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

from agent.evidence import Observation, intact

Cause = Literal["pool_exhaustion", "downstream_timeout", "bad_configuration"]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Claim(Schema):
    cause: Cause
    citations: list[str]
    confidence: Literal["high", "medium", "low"]


class Ranking(Schema):
    claims: list[Claim]


class Timeline(Schema):
    events: list[str]


class Verdict(Schema):
    supported: bool
    conflicting: bool
    citations: list[str]


class Decision(Schema):
    action: Literal["approve", "reject", "guide"]
    guidance: str = Field(default="", max_length=400)


def timeline(rows: list[Observation], selection: Timeline | None = None) -> Timeline:
    selected = set(selection.events) if selection else set()
    events: dict[str, Observation] = {}
    for row in sorted(rows, key=lambda r: r["at"]):
        source, d = row["source"], row["data"]
        if source not in ("deploy", "log", "metric", "postgres"):
            continue
        # Keep the first occurrence of each error and each signal even if the model omitted it.
        key = source + str(d.get("message", d.get("name", row["id"])))
        if key not in events or row["id"] in selected:
            events.setdefault(key, row)
            if row["id"] in selected:
                events[row["id"]] = row
    return Timeline(events=list(dict.fromkeys(r["id"] for r in events.values())))


def invalid_rate(changes: dict) -> bool:
    if "TAX_RATE" not in changes:
        return False
    try:
        float(changes["TAX_RATE"])
    except (ValueError, TypeError):
        return True
    return False


def proofs(rows: list[Observation]) -> Ranking:
    signals: list[Claim] = []

    def metric(name: str, threshold: float) -> Observation | None:
        return next((r for r in rows if r["source"] == "metric" and
                     r["data"]["name"] == name and r["data"]["value"] >= threshold), None)

    def log(message: str) -> Observation | None:
        return next((r for r in rows if r["source"] == "log" and
                     r["data"]["severity"] == "ERROR" and r["data"]["message"] == message), None)

    def add(cause: Cause, *facts: Observation | None) -> None:
        if all(facts):
            signals.append(Claim(cause=cause, citations=[r["id"] for r in facts if r],
                                 confidence="high"))

    errors = metric("error_fraction", .10)
    lock = next((r for r in rows if r["source"] == "postgres" and
                 r["data"]["waiting"] > 0 and any(s["blockers"] for s in r["data"]["sessions"])), None)
    add("pool_exhaustion", log("checkout pool acquisition timeout after 180ms"),
        lock, metric("pool_fraction", .95), errors)
    add("downstream_timeout", log("pricing upstream deadline exceeded after 1250ms"),
        metric("p99_seconds", 1.0), errors)
    conversion = log("invalid configuration: TAX_RATE must be numeric")
    release = next((r for r in rows if r["source"] == "deploy" and
                    invalid_rate(r["data"]["changes"]) and
                    conversion and r["at"] <= conversion["at"]), None)
    if release and conversion:
        errors = next((r for r in rows if r["source"] == "metric" and
                       r["data"]["name"] == "error_fraction" and
                       r["data"]["value"] >= .10 and r["at"] >= release["at"]), None)
        add("bad_configuration", conversion, release, errors)
    return Ranking(claims=signals)


def validate(rows: list[Observation], ranking: Ranking, verdict: Verdict, since: str) -> bool:
    expected = proofs(rows).claims
    if len(expected) != 1 or len(ranking.claims) != 1 or not verdict.supported or verdict.conflicting:
        return False
    claim, reference = ranking.claims[0], expected[0]
    citations = set(claim.citations)
    if claim.cause != reference.cause or len(citations) != len(claim.citations):
        return False
    # Recompute proof from exactly the cited subset. Multiple real logs may show the same failure.
    subset = [r for r in rows if r["id"] in citations]
    bundle = proofs(subset).claims
    if len(bundle) != 1 or bundle[0].cause != claim.cause or set(bundle[0].citations) != citations:
        return False
    if set(verdict.citations) != citations or claim.confidence == "low":
        return False
    index = {r["id"]: r for r in rows}
    errors = {r["data"]["message"] for r in rows if r["source"] == "log"
              and r["data"]["severity"] == "ERROR"}
    return len(errors) == 1 and all(
        intact(index[c]) and datetime.fromisoformat(index[c]["at"]) >= datetime.fromisoformat(since)
        for c in citations)


PLANS: dict[str, list[str]] = {
    "pool_exhaustion": [
        "Stop new checkout retries and drain traffic from the affected instance.",
        "Re-sample pg_blocking_pids(pid) for sr_checkout. Confirm the blocker owner and transaction age with the DBA.",
        "Have the owner end the long transaction. Use a separate DBA change approval for any cancellation.",
        "Verify zero lock waiters, pool utilization below 80% and no new 503s for five minutes."
    ],
    "downstream_timeout": [
        "Open the pricing circuit breaker and disable retries for non-idempotent checkout requests.",
        "Route the pricing client to its last healthy revision and send a canary checkout.",
        "Restore traffic gradually after p99 stays below one second and 504s stop for five minutes."
    ],
    "bad_configuration": [
        "Freeze checkout rollout and compare TAX_RATE with the last approved configuration.",
        "Restore TAX_RATE=0.08 on a canary revision and verify a 12.00 order totals 12.96.",
        "Promote the healthy revision after five minutes without conversion errors or new 500s.",
        "Require startup validation of numeric configuration before the next rollout."
    ]
}
