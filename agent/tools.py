from datetime import datetime
from langchain_core.tools import BaseTool, tool

from agent.db import Pool
from agent.evidence import Observation
from agent.providers import DatabaseProvider, LogsProvider, MetricsProvider
from agent.rag import retrieve


def diagnostics(db: DatabaseProvider, logs: LogsProvider, metrics: MetricsProvider,
                pool: Pool) -> list[BaseTool]:
    @tool
    def query_prometheus_metrics(since: str) -> list[Observation]:
        """Read scoped PromQL error, tail latency, pool, CPU and memory peaks."""
        return metrics.query(datetime.fromisoformat(since))

    @tool
    def inspect_postgres_health() -> list[Observation]:
        """Inspect current checkout waiters, blockers and slow statement statistics."""
        return db.health()

    @tool
    def search_application_logs(incident: str, since: str, severity: str = "ERROR",
                                trace_id: str | None = None) -> list[Observation]:
        """Filter checkout logs by incident, severity, time and optional request trace."""
        return logs.search(incident, datetime.fromisoformat(since), severity, trace_id)

    @tool
    def get_recent_deployments(incident: str, since: str) -> list[Observation]:
        """Look up timestamped release and configuration deltas."""
        return db.deployments(incident, datetime.fromisoformat(since))

    @tool
    def search_runbooks_rag(query: str) -> list[Observation]:
        """Retrieve Markdown sections using dense and lexical ranking."""
        return retrieve(pool, query)

    return [query_prometheus_metrics, inspect_postgres_health, search_application_logs,
            get_recent_deployments, search_runbooks_rag]
