"""Private API. All work runs within a request, including on Cloud Run."""
from contextlib import asynccontextmanager, contextmanager, nullcontext
from time import monotonic
from typing import Any, AsyncIterator, Iterator
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from agent.db import make_pool
from agent.evidence import now
from agent.graph import build
from agent.models import factory
from agent.policy import Decision
from agent.providers import Postgres, Prometheus
from agent.rag import encoder
from agent.tools import diagnostics
from chaos.driver import Scenario, traffic
from common.config import authorize, event, settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global pool, graph
    cfg = settings()
    encoder()
    with make_pool() as pool:
        pg = Postgres(pool)
        graph = build(diagnostics(pg, pg, Prometheus(), pool), factory(cfg), PostgresSaver(pool),
                      cfg.max_rounds, 30 if cfg.metrics_provider == "gmp" else 2)
        yield


app = FastAPI(lifespan=lifespan)
api = APIRouter(prefix="/api", dependencies=[Depends(authorize)])


class Alert(BaseModel):
    symptom: str = Field(min_length=3, max_length=300)


class Review(Decision):
    expected_round: int = Field(ge=1, le=4)


class Experiment(BaseModel):
    scenario: Scenario


@app.get("/healthz")
def health() -> dict:
    with pool.connection() as conn:
        conn.execute("SELECT 1 FROM runbooks LIMIT 1")
    return {"ok": True}


@api.get("/incidents")
def recent() -> dict:
    with pool.connection() as conn:
        rows = conn.execute("""SELECT id,started_at,symptom,status FROM incidents
                                ORDER BY started_at DESC LIMIT 15""").fetchall()
    return {"items": rows, "model": settings().llm_provider, "chaos": settings().enable_chaos}


@api.post("/incidents", status_code=201)
def create(alert: Alert) -> dict:
    key = uuid4()
    with pool.connection() as conn:
        conn.execute("INSERT INTO incidents(id,symptom) VALUES (%s,%s)", (key, alert.symptom))
    return {"id": key}


@api.get("/incidents/{key}")
def read(key: UUID) -> dict:
    with pool.connection() as conn:
        row = conn.execute("SELECT * FROM incidents WHERE id=%s", (key,)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown incident")
        row["events"] = conn.execute("""SELECT node,at,detail FROM node_events
            WHERE incident_id=%s ORDER BY seq""", (key,)).fetchall()
    return row


@contextmanager
def lock(name: str) -> Iterator[None]:
    with pool.connection() as conn:
        acquired = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0)) AS ok",
                                (name,)).fetchone()["ok"]
        if not acquired:
            raise HTTPException(409, "Another investigation is active. Please retry shortly.")
        try:
            yield
        finally:
            conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s,0))", (name,))


def record(key: UUID, node: str, detail: str, snapshot: dict, status: str = "running") -> None:
    with pool.connection() as conn, conn.transaction():
        conn.execute("UPDATE incidents SET status=%s,snapshot=%s WHERE id=%s",
                     (status, Jsonb(snapshot), key))
        conn.execute("INSERT INTO node_events(incident_id,node,detail) VALUES (%s,%s,%s)",
                     (key, node, detail))
    event("node update", incident=key, node=node, status=status)


def projection(state: dict) -> dict:
    keys = ["calls", "evidence", "timeline", "round", "report"]
    if state.get("valid"):
        keys.append("ranking")
    view = {name: state[name] for name in keys if name in state}
    view["can_guide"] = state.get("round", 0) < settings().max_rounds
    return view


def advance(key: UUID, scenario: Scenario | None = None, decision: Review | None = None,
            recover: bool = False) -> dict:
    cfg = {"configurable": {"thread_id": str(key)}, "recursion_limit": 64}
    with lock(str(key)), lock("checkout-experiment") if scenario or recover or (
            decision and decision.action == "guide") else nullcontext():
        row = read(key)
        status = row["status"]
        start = monotonic()
        initial: Any = None
        state: dict = {}
        if recover:
            if status not in ("failed", "running"):
                raise HTTPException(409, "No interrupted execution")
            saved = graph.get_state(cfg)
            if not saved.values:
                raise HTTPException(409, "No checkpoint yet. Launch a new incident.")
            if saved.interrupts or not saved.next:
                record(key, "restored", "Recovered checkpoint", projection(saved.values),
                       "review" if saved.interrupts else "complete")
                return read(key)
            state = dict(saved.values)
        elif decision:
            if status != "review":
                raise HTTPException(409, "This incident is not awaiting review")
            if decision.expected_round != row["snapshot"]["round"]:
                raise HTTPException(409, "Review changed. Reload the latest evidence.")
            if decision.action == "guide" and (
                not decision.guidance.strip() or not row["snapshot"]["can_guide"]):
                raise HTTPException(422, "Guidance requires text and another available round")
            state = dict(graph.get_state(cfg).values)
            initial = Command(resume=decision.model_dump(exclude={"expected_round"}))
        elif status != "new":
            raise HTTPException(409, "This incident already started")
        else:
            initial = {"incident": str(key), "symptom": row["symptom"], "since": now().isoformat()}
        try:
            record(key, "resume" if decision or recover else "start",
                   decision.action if decision else "Collecting observations", projection(state))
            with traffic(pool, key, scenario) if scenario else nullcontext():
                if scenario:
                    initial["since"] = read(key)["started_at"].isoformat()
                    record(key, "sampling", "Traffic active · querying sources", {})
                for update in graph.stream(initial, cfg, stream_mode="updates", durability="sync"):
                    for node, delta in update.items():
                        if node == "__interrupt__":
                            continue
                        if isinstance(delta, dict):
                            state.update(delta)
                        detail = "Completed"
                        if node == "router":
                            detail = ", ".join(c["name"] for c in state["messages"][-1].tool_calls)
                        if node == "validator":
                            detail = "Grounded" if state["valid"] else "Evidence insufficient"
                        record(key, node, detail, projection(state))
            saved = graph.get_state(cfg)
            view = projection(saved.values)
            duration = round(monotonic() - start, 2)
            view["elapsed_s"] = round(row["snapshot"].get("elapsed_s", 0) + duration, 2)
            if saved.interrupts:
                record(key, "approval", "Waiting for engineer", view, "review")
            elif "report" in view:
                record(key, "finished", "Report ready", view, "complete")
            else:
                raise RuntimeError("Unexpected graph exit")
        except Exception as exc:
            record(key, "failure", type(exc).__name__, projection(state), "failed")
            event("investigation failed", "ERROR", incident=key, error=type(exc).__name__)
            raise HTTPException(502, f"Investigation failed ({type(exc).__name__})") from exc
    return read(key)


@api.post("/incidents/{key}/start")
def launch(key: UUID, experiment: Experiment) -> dict:
    if not settings().enable_chaos:
        raise HTTPException(403, "Chaos disabled")
    return advance(key, scenario=experiment.scenario)


@api.post("/incidents/{key}/resume")
def resume(key: UUID, decision: Review) -> dict:
    return advance(key, decision=decision)


@api.post("/incidents/{key}/recover")
def recover_run(key: UUID) -> dict:
    return advance(key, recover=True)


app.include_router(api)
