"""A deliberately small checkout workload. Faults expire with each request."""
import asyncio
import os
from contextlib import asynccontextmanager
from time import monotonic
from typing import AsyncIterator, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, FastAPI, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from psycopg_pool import ConnectionPool, PoolTimeout

from common.config import authorize, event, settings

requests = Counter("sr_checkout_requests", "Completed checkouts", ["status"])
for status in ("200", "500", "503", "504"):
    requests.labels(status)
duration = Histogram("sr_checkout_seconds", "End-to-end checkout time",
                     buckets=(.01, .05, .1, .2, .5, 1, 1.5, 2, 3, 5))
pressure = Gauge("sr_pool_fraction", "Checked out / capacity")
capacity = 3


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global pool, audit, client
    opts = {"conninfo": settings().dsn, "open": False}
    pool = ConnectionPool(**opts, min_size=capacity, max_size=capacity,
                          kwargs={"application_name": "sr_checkout",
                                  "options": "-c statement_timeout=12000"})
    audit = ConnectionPool(**opts, min_size=1, max_size=4,
                           kwargs={"application_name": "sr_audit"})
    pool.open(wait=True)
    audit.open(wait=True)
    pressure.set_function(lambda: (capacity - pool.get_stats()["pool_available"]) / capacity)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{os.getenv('PORT', '8080')}",
                          trust_env=False) as client:
            yield
    finally:
        pool.close()
        audit.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/healthz")
async def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.get("/pricing", dependencies=[Depends(authorize)])
async def pricing(slow: bool = False) -> dict[str, int]:
    if slow and settings().enable_chaos:
        await asyncio.sleep(1.9)
    return {"price": 12}


@app.post("/checkout/{incident}", dependencies=[Depends(authorize)])
def checkout(incident: UUID, response: Response,
             mode: Literal["normal", "hold", "slow"] = "normal") -> dict[str, str]:
    if mode != "normal" and not settings().enable_chaos:
        raise HTTPException(403, "Chaos disabled")
    start, trace = monotonic(), uuid4()
    status, message = 200, "checkout succeeded"
    try:
        with audit.connection() as conn:
            row = conn.execute("""SELECT changes->>'TAX_RATE' FROM deployments
                WHERE incident_id=%s ORDER BY at DESC LIMIT 1""", (incident,)).fetchone()
        rate = float(row[0] if row and row[0] is not None else "0.08")
        with pool.connection(timeout=.18) as conn:
            conn.execute("SELECT id FROM orders WHERE id=1")
            if mode == "hold":
                conn.execute("UPDATE orders SET touches=touches+1 WHERE id=1")
                conn.execute("SELECT pg_sleep(2.4)")
        quote = client.get("/pricing", params={"slow": mode == "slow"}, timeout=1.25,
                           headers={"X-Internal-Token": settings().internal_token.get_secret_value()})
        quote.raise_for_status()
        message = f"total={quote.json()['price'] * (1 + rate):.2f}"
    except PoolTimeout:
        status, message = 503, "checkout pool acquisition timeout after 180ms"
    except httpx.TimeoutException:
        status, message = 504, "pricing upstream deadline exceeded after 1250ms"
    except ValueError:
        status, message = 500, "invalid configuration: TAX_RATE must be numeric"
    finally:
        duration.observe(monotonic() - start)
    requests.labels(str(status)).inc()
    if status >= 500:
        with audit.connection() as conn:
            conn.execute("""INSERT INTO app_logs(incident_id,severity,trace_id,message)
                VALUES (%s,'ERROR',%s,%s)""", (incident, trace, message))
        event(message, "ERROR", incident_id=incident, trace_id=trace, status=status)
    response.status_code = status
    return {"message": message, "trace_id": str(trace)}
