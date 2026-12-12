"""Canonical, serializable observations. No model can manufacture an observation."""
import hashlib
import json
from datetime import UTC, datetime
from typing import Any, TypedDict


class Observation(TypedDict):
    id: str
    source: str
    at: str
    data: dict[str, Any]


def now() -> datetime:
    return datetime.now(UTC)


def observe(source: str, at: datetime, **data: Any) -> Observation:
    timestamp = at.astimezone(UTC).isoformat(timespec="microseconds")
    raw = json.dumps([source, timestamp, data], sort_keys=True, default=str, allow_nan=False)
    return {"id": hashlib.sha256(raw.encode()).hexdigest()[:12],
            "source": source, "at": timestamp, "data": json.loads(raw)[2]}


def intact(row: Observation) -> bool:
    return observe(row["source"], datetime.fromisoformat(row["at"]), **row["data"]) == row
