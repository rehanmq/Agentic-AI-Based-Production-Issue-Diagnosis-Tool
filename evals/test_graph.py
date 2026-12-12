"""Real StateGraph, ToolNode and interrupt semantics, no database required."""
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent.evidence import now, observe
from agent.graph import build
from agent.models import Offline


def example(healthy: bool):
    @tool
    def inspect_postgres_health() -> list:
        """Observe Postgres."""
        return []

    @tool
    def query_prometheus_metrics(since: str) -> list:
        """Observe metrics."""
        return [observe("metric", now(), name="error_fraction", value=.8),
                observe("metric", now(), name="p99_seconds", value=1.2)]

    @tool
    def get_recent_deployments(incident: str, since: str) -> list:
        """Observe releases."""
        return []

    @tool
    def search_application_logs(incident: str, since: str) -> list:
        """Observe logs."""
        return [] if healthy else [observe("log", now(), severity="ERROR",
            message="pricing upstream deadline exceeded after 1250ms")]

    @tool
    def search_runbooks_rag(query: str) -> list:
        """Retrieve context."""
        return []

    return [inspect_postgres_health, query_prometheus_metrics, get_recent_deployments,
            search_application_logs, search_runbooks_rag]


def test_interrupt_recompile_guide_and_reject() -> None:
    cfg = {"configurable": {"thread_id": "example"}}
    saver = InMemorySaver()
    graph = build(example(False), Offline(), saver, 2, 0)
    result = graph.invoke(dict(incident="example", symptom="slow checkout", since=now().isoformat()), cfg)
    assert result["__interrupt__"] and "report" not in result
    graph = build(example(False), Offline(), saver, 2, 0)
    guided = graph.invoke(Command(resume={"action":"guide","guidance":"check database"}), cfg)
    assert guided["round"] == 2 and guided["__interrupt__"]
    report = graph.invoke(Command(resume={"action":"reject"}), cfg)["report"]
    assert report["steps"] == [] and report["outcome"] == "reject"


def test_budget_exhaustion() -> None:
    graph = build(example(True), Offline(), InMemorySaver(), 2, 0)
    result = graph.invoke(dict(incident="unknown", symptom="503s", since=now().isoformat()),
                          {"configurable":{"thread_id":"unknown"}})
    assert result["report"]["outcome"] == "inconclusive"
    assert result["report"]["tool_calls"] == 10
    assert not result["report"]["steps"] and not result["report"]["causes"]
