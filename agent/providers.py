import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, TYPE_CHECKING
import httpx

if TYPE_CHECKING:
    from agent.db import Pool
from agent.evidence import Observation, now, observe
from common.config import access_token, settings


class MetricsProvider(Protocol):
    def query(self, since: datetime) -> list[Observation]: ...


class LogsProvider(Protocol):
    def search(self, incident: str, since: datetime, severity: str,
               trace_id: str | None) -> list[Observation]: ...


class DatabaseProvider(Protocol):
    def health(self) -> list[Observation]: ...
    def deployments(self, incident: str, since: datetime) -> list[Observation]: ...


@dataclass
class Postgres:
    pool: "Pool"

    def search(self, incident: str, since: datetime, severity: str = "ERROR",
               trace_id: str | None = None) -> list[Observation]:
        with self.pool.connection() as conn:
            rows = conn.execute("""SELECT at, trace_id, message, severity, id AS log_id
                FROM app_logs WHERE incident_id=%s AND at BETWEEN %s AND clock_timestamp()
                AND severity=%s AND (%s::uuid IS NULL OR trace_id=%s::uuid)
                ORDER BY at ASC LIMIT 8""",
                (incident, since, severity, trace_id, trace_id)).fetchall()
        return [observe("log", r.pop("at"), **r) for r in rows]

    def deployments(self, incident: str, since: datetime) -> list[Observation]:
        with self.pool.connection() as conn:
            rows = conn.execute("""SELECT at,image,changes,id AS deployment_id FROM deployments
              WHERE incident_id=%s AND at BETWEEN %s AND clock_timestamp() ORDER BY at DESC LIMIT 5""",
              (incident, since)).fetchall()
        return [observe("deploy", r.pop("at"), **r) for r in rows]

    def health(self) -> list[Observation]:
        with self.pool.connection() as conn:
            sample = conn.execute("""SELECT clock_timestamp() AS at,
              count(*) FILTER(WHERE state='active') AS active,
              count(*) FILTER(WHERE state LIKE 'idle%') AS idle,
              count(*) FILTER(WHERE wait_event_type='Lock') AS waiting,
              coalesce(jsonb_agg(jsonb_build_object('pid',pid,'event',wait_event,
                'blockers',pg_blocking_pids(pid),'started',xact_start,
                'duration_ms',round(extract(epoch FROM (clock_timestamp()-query_start))*1000)))
                FILTER(WHERE state='active'),'[]') AS sessions
              FROM pg_stat_activity WHERE application_name='sr_checkout'""").fetchone()
            result = [observe("postgres", sample.pop("at"), **sample)]
            try:
                queries = conn.execute("""SELECT left(query,150) AS statement, calls,
                    mean_exec_time AS mean_ms, max_exec_time AS max_ms
                    FROM pg_stat_statements WHERE userid='checkout'::regrole
                    AND dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
                    ORDER BY mean_exec_time DESC LIMIT 4""").fetchall()
                result.append(observe("statements", now(), slowest=queries))
            except Exception as exc:
                result.append(observe("unavailable", now(), tool="pg_stat_statements",
                                      reason=type(exc).__name__))
        return result


def expressions(window: str) -> dict[str, str]:
    total = f"sum(rate(sr_checkout_requests_total[{window}]))"
    buckets = f"sum by (le) (rate(sr_checkout_seconds_bucket[{window}]))"
    return {
        "error_fraction": f'sum(rate(sr_checkout_requests_total{{status=~"5.."}}[{window}])) / {total}',
        "p95_seconds": f"histogram_quantile(0.95, {buckets})",
        "p99_seconds": f"histogram_quantile(0.99, {buckets})",
        "pool_fraction": "max(sr_pool_fraction)",
        "cpu_cores": f"sum(rate(process_cpu_seconds_total{{job=\"checkout\"}}[{window}]))",
        "memory_bytes": 'sum(process_resident_memory_bytes{job="checkout"})',
    }


class Prometheus:
    """Return the largest finite evaluation of each expression in the incident window."""
    def query(self, since: datetime) -> list[Observation]:
        cfg = settings()
        managed = cfg.metrics_provider == "gmp"
        url, headers = cfg.prometheus_url.rstrip("/"), {}
        if managed:
            url = f"https://monitoring.googleapis.com/v1/projects/{cfg.gcp_project}/location/global/prometheus"
            headers["Authorization"] = "Bearer " + access_token()
        end = now()
        values = expressions("60s" if managed else "4s")
        # Avoid attributing a previous experiment's rolling rate to a new incident.
        # Require one full local range window. GMP needs two 30 s scrapes.
        first = since.timestamp() + (60 if managed else 4)

        def fetch(item: tuple[str, str]) -> Observation:
            name, expr = item
            if managed:
                expr = (expr.replace('{job="checkout"}', '{service_name="sr-target"}')
                        .replace('sr_checkout_requests_total{status', 'sr_checkout_requests_total{service_name="sr-target",status')
                        .replace('sr_checkout_requests_total[', 'sr_checkout_requests_total{service_name="sr-target"}[')
                        .replace('sr_checkout_seconds_bucket[', 'sr_checkout_seconds_bucket{service_name="sr-target"}[')
                        .replace('sr_pool_fraction)', 'sr_pool_fraction{service_name="sr-target"})'))
            try:
                resp = client.get(url + "/api/v1/query_range", params={
                    "query": expr, "start": first, "end": end.timestamp(),
                    "step": "5" if managed else "1"})
                resp.raise_for_status()
                samples = [(float(v), float(t)) for series in resp.json()["data"]["result"]
                           for t, v in series["values"] if math.isfinite(float(v))]
                if not samples:
                    return observe("unavailable", end, tool=name, reason="no samples", promql=expr)
                value, t = max(samples)
                return observe("metric", datetime.fromtimestamp(t, UTC),
                               name=name, value=value, promql=expr)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                return observe("unavailable", end, tool=name, reason=type(exc).__name__, promql=expr)

        with httpx.Client(headers=headers, timeout=6) as client, ThreadPoolExecutor(6) as workers:
            return list(workers.map(fetch, values.items()))
