# Signalroom · system design

The operator investigates a checkout incident using the same code locally and in a private Cloud Run environment. The fault controller knows the scenario. The graph receives only a symptom, time window and incident ID. Only the target writes simulated application telemetry. No diagnostic tool can change a workload.

## Deployment topology

```mermaid
flowchart TD
  Operator --> UI["Dashboard · Compose ui / Cloud Run"]
  UI --> API["Investigator · Compose agent / Cloud Run"]
  API --> Graph["LangGraph + PostgresSaver"]
  API --> Load["Bounded load driver"]
  Load --> App["Checkout · Compose target / Cloud Run"]
  Graph --> Store["Postgres 16 + vector · local / Cloud SQL"]
  App --> Store
  App --> Logs["JSON stdout · docker logs / Cloud Logging"]
  Metrics["Prometheus · local / GMP sidecar"] -->|scrape| App
  Graph -->|PromQL| Metrics
  Graph --> Model["Offline policy / OpenAI-compatible / Vertex"]
  Secrets["Local env / Secret Manager"] --> API
```

On GCP the collector writes to Managed Service for Prometheus and the agent queries the managed API. The dashboard proxies API requests over a private service identity. The target emits a structured SQL copy of error events for consistent time and trace filtering. External model calls are opt-in.

## State transitions

```mermaid
flowchart TD
  Start --> Triage["Triage + recent deploys"]
  Triage --> Router["Order scoped calls"]
  Router --> Tools["ToolNode"]
  Tools --> Collect["Normalize and merge observations"]
  Collect --> Timeline["Order exact event references"]
  Timeline --> Hypotheses["Rank candidates"]
  Hypotheses --> Validate["Check source, value, time and conflicts"]
  Validate -->|weak and budget remains| Router
  Validate -->|inconclusive| Report
  Validate -->|grounded| Gate["Interrupt for engineer"]
  Gate -->|guidance and budget remains| Router
  Gate -->|approve or reject| Report["Postmortem and gated plan"]
  Report --> End
```

A thread is keyed by incident UUID. Only the start/resume handler advances it, under a Postgres advisory lock. Node updates go to a small read model for live polling. Checkpoints own graph state across restarts. A separate lock serializes experiments because histogram series are deliberately low cardinality. Review never holds a lock or requires a running instance. Approval releases a written plan only.

## Relational model

| Relation | Identity and important columns | Purpose |
|---|---|---|
| incidents | id UUID, symptom, started_at, status, snapshot JSONB | Live view and final report |
| node_events | sequence, incident_id, node, at, detail | Execution journal |
| deployments | id, incident_id, at, image, changes JSONB | Release observations |
| app_logs | id, incident_id, at, severity, trace_id, message | Scoped log evidence |
| orders | id, touches | Hot row for real lock contention |
| runbooks | section, body, embedding vector(384), terms tsvector | Hybrid cosine and full-text search |
| checkpoints, checkpoint_blobs, checkpoint_writes, checkpoint_migrations | Managed by PostgresSaver.setup | Durable graph and interrupts |

The SQL in db/schema.sql defines indexes and constraints. Tool results carry IDs derived from their exact source, event time and payload. Model outputs reference IDs, never SQL or executable commands. Missing or contradictory evidence fails closed.

## Repository map

| Location | Responsibility |
|---|---|
| docker-compose.yml, prometheus.yml, .env.example | Local runtime |
| db/, common/ | Schema, settings, logging and authentication |
| target_app/, chaos/ | Checkout and bounded concurrent traffic |
| runbooks/, agent/rag.py | Markdown and index |
| agent/ | Providers, diagnostic tools, inference, graph, API |
| ui/ | Stateless gateway and browser assets |
| evals/, .github/workflows/ | Policy tests and live stack evaluations |
| deploy/gcp/ | Container builds, private services and infrastructure |
| docs/ | Architecture and operations |
