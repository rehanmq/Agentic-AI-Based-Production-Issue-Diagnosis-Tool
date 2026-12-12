"""Generate bounded, request-scoped load against the configured checkout service only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, Lock
from time import monotonic
from typing import Iterator, Literal
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb

from agent.db import Pool
from common.config import event, service_headers, settings

Scenario = Literal["pool", "timeout", "config"]


@contextmanager
def traffic(pool: Pool, key: UUID, scenario: Scenario) -> Iterator[None]:
    cfg = settings()
    if not cfg.enable_chaos:
        raise RuntimeError("Fault injection disabled")
    url = cfg.target_url
    stop, guard = Event(), Lock()
    headers = service_headers(url)
    mode = {"pool": "hold", "timeout": "slow", "config": "normal"}[scenario]
    expected = {"pool": 503, "timeout": 504, "config": 500}[scenario]
    errors: list[int] = []
    deadline = monotonic() + cfg.warmup_seconds + 18

    def worker() -> None:
        while not stop.is_set() and monotonic() < deadline:
            try:
                result = client.post(f"/checkout/{key}", params={"mode": mode})
                if result.status_code == expected:
                    with guard:
                        errors.append(result.status_code)
            except httpx.TransportError as exc:
                event("load transport failure", "WARNING", error=type(exc).__name__)
            stop.wait(.28 if scenario == "pool" else .45)

    with httpx.Client(base_url=url, headers=headers, timeout=14) as client:
        # Establish a healthy request before the configuration change.
        client.post(f"/checkout/{key}").raise_for_status()
        with pool.connection() as conn, conn.transaction():
            conn.execute("UPDATE incidents SET started_at=clock_timestamp() WHERE id=%s", (key,))
            if scenario == "config":
                conn.execute("""INSERT INTO deployments(incident_id,image,changes)
                    VALUES (%s,'checkout:2.8.1',%s)""", (key, Jsonb({"TAX_RATE": "eight_percent"})))
        count = {"pool": 6, "timeout": 3, "config": 2}[scenario]
        with ThreadPoolExecutor(count) as executor:
            futures = [executor.submit(worker) for _ in range(count)]
            try:
                stop.wait(cfg.warmup_seconds)
                for future in futures:
                    if future.done():
                        future.result()
                if not errors:
                    raise RuntimeError(f"Expected HTTP {expected} was not observed")
                event("fault observed", incident=key, status=expected)
                yield
            finally:
                stop.set()
