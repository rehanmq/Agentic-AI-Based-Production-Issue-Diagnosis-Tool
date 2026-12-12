# Agentic AI Based Production Issue Diagnosis Tool

**An agentic incident diagnosis lab for a checkout API.** Reproduce a failure, follow a LangGraph investigation, inspect timestamped evidence and decide whether to release a recovery plan. The same generic alert works for all three experiments.

[Architecture, workflow and schema](docs/design.md) · [GCP deployment](deploy/gcp/README.md) · [Evidence policy](agent/policy.py) · [Evaluation suite](evals/)

## Quick start

Install Docker Desktop or Docker Engine with the Compose v2 plugin. Allow several GB of disk space and at least 4 GB of memory for Docker. The host only needs Python 3.9+ to generate local credentials. Containers run Python 3.12. Run the following commands from the directory containing this README.

```bash
python3 configure.py
docker compose config -q
docker compose up --build -d --wait --wait-timeout 240
```

Open **[localhost:8080](http://localhost:8080)**. Choose **Deployment misconfiguration**, keep the generic checkout alert and click **Run investigation**. A healthy lab should show the changed configuration, HTTP 500 symptoms and rising error fraction. Select a citation to examine its raw value. Review the plan or reject it. Download the incident JSON after the decision.

The first build needs internet access to download the images, Python packages and BGE embedding weights. The model is cached in the agent image. Subsequent investigations default to a deterministic, no-key inference policy and use local semantic retrieval. A remote generative model is optional. Keep the generated .env file private. Run the generator once per checkout. It refuses to replace existing credentials.

To follow activity in a separate terminal, use the following commands.

```bash
docker compose ps -a
docker compose logs -f agent target
```

The init container exits successfully after provisioning roles, schema, LangGraph tables and Markdown vectors. Only the UI and Prometheus bind to host loopback. [Prometheus targets](http://localhost:9090/targets) should show checkout as UP. To pause the lab while retaining incidents, run `docker compose down`. To restart, run `docker compose up -d --wait`. **The optional command `docker compose down -v` erases all local incidents, credentials stored by Postgres and checkpoints.**

## Demonstrate the three failures

Run one experiment at a time. These commands call the private API from inside the agent container. Each prints a dashboard link and stops at the human decision.

```bash
docker compose exec agent python -m chaos.run pool
docker compose exec agent python -m chaos.run timeout
docker compose exec agent python -m chaos.run config
```

| Experiment | Observable behavior | Minimum proof for a diagnosis |
|---|---|---|
| Pool exhaustion | Six concurrent clients compete for three connections. The lock owner sleeps 2.4 seconds inside a transaction. Waiters hold the other connections. Borrowers time out after 180 ms and receive 503. | Pool timeout log, a real blocking PID and waiting session, pool fraction ≥ 0.95, error fraction ≥ 0.10 |
| Cascading latency | Pricing takes 1.9 seconds. Checkout stops waiting after 1.25 seconds and returns 504. | Pricing deadline log, histogram p99 ≥ 1 second, error fraction ≥ 0.10 |
| Bad release | A recorded checkout image changes TAX_RATE to a nonnumeric string after a successful baseline request. Checkout reads that value and returns 500. | Matching configuration change before the conversion error, error log and post-release error fraction ≥ 0.10 |

The load driver checks for real HTTP failures before the graph starts. It passes only the incident ID, time boundary and alert to the graph. A separate audit pool records errors even when the checkout pool is full. Load stops automatically, outstanding transactions drain and the next incident has its own release history. The simulator never points at a user-supplied workload through the dashboard.

### Inspect the evidence

The timeline orders actual observations in UTC. Prometheus timestamps are query evaluation times. Histogram percentiles are estimates, and the stored peak of each expression can occur at a different instant. Expand **Raw observation** for the PromQL expression, precise timestamp, source payload and evidence ID. The Evidence tab includes the top three runbook sections, current waiters, cumulative statement timings and any unavailable sources.

Try these expressions in [Prometheus](http://localhost:9090) while running a scenario. Use the graph view and a short retrospective range after traffic stops.

```promql
sum(rate(sr_checkout_requests_total{status=~"5.."}[4s])) / sum(rate(sr_checkout_requests_total[4s]))
```

```promql
histogram_quantile(0.99, sum by (le) (rate(sr_checkout_seconds_bucket[4s])))
```

```bash
docker compose exec db psql -U investigator -d signalroom -c \
  "SELECT pid, state, wait_event, pg_blocking_pids(pid) FROM pg_stat_activity WHERE application_name='sr_checkout'"
```

### Prove pause and resume

1. Start a run and wait for **Awaiting review**. Copy its URL.
2. Run `docker compose restart agent`. Wait until the service is healthy, then reopen that URL.
3. Select **Reinvestigate** after entering guidance such as a trace UUID from an error. A second diagnostic pass keeps the previous observations. The default budget permits two passes in total.
4. Approve to reveal the written steps. Reject to generate a summary without steps. An outdated review round or duplicate decision returns HTTP 409.

The graph pauses with `interrupt()`. Resumption uses `Command(resume=...)` on the same UUID. The control plane never invokes a remediation tool. There are no credentials for rolling back a release or terminating production sessions. A failed or disconnected investigation can be recovered from the latest available checkpoint via **Recover checkpoint**. A crash before the first checkpoint requires a new investigation.

## Model configuration

Edit the generated environment file, then run `docker compose up -d --force-recreate agent`. The dashboard header displays the selected provider.

| Variable | Usage |
|---|---|
| LLM_PROVIDER | `offline` for reproducible rule-based decisions, `openai` for a compatible Chat Completions endpoint, `vertex` for Google's compatible endpoint |
| LLM_MODEL | Exact model ID enabled for your account. Use the provider's model name, including its namespace when required. |
| LLM_BASE_URL | OpenAI-compatible API root ending in /v1. Defaults to https://api.openai.com/v1. The server must support strict JSON Schema responses. |
| LLM_API_KEY | Needed by authenticated OpenAI-compatible endpoints. Leave empty for an unauthenticated local model. |
| GCP_PROJECT, GCP_LOCATION | Vertex project and supported location. The agent obtains tokens with Application Default Credentials. |
| PROMETHEUS_URL | Local Prometheus root, reachable from the agent container. The GCP script instead sets METRICS_PROVIDER=gmp. |
| DATABASE_URL | Role-specific PostgreSQL DSN injected into each service by Compose or Secret Manager. Use the Cloud SQL Auth Proxy or a private connection outside Compose. |
| ENABLE_CHAOS | Set explicitly on the target and agent. Compose enables the lab. The GCP script defaults to disabled. |

For a local Vertex experiment, use `gcloud auth application-default login` with an authorized development identity and mount your ADC file read-only. Create a Compose override outside source control with the following content. Use `docker compose -f docker-compose.yml -f /absolute/path/to/override.yml up -d agent` with the actual override path.

```yaml
services:
  agent:
    environment:
      GOOGLE_APPLICATION_CREDENTIALS: /tmp/gcp-adc.json
    volumes:
      - ${HOME}/.config/gcloud/application_default_credentials.json:/tmp/gcp-adc.json:ro
```

On Linux the container user must have permission to read the mounted file. Prefer Cloud Run service identity for hosted inference. External inference transmits the alert, guidance and observations to the configured provider. Use synthetic data only. An invalid structured response fails the request and never unlocks a plan.

## Automated evaluation

With the stack running in offline mode, execute the following commands.

```bash
docker compose exec -T agent python -m pytest -q evals
docker compose exec -T -e LIVE=1 agent python -m pytest -q -s evals
```

The first command exercises policy rules, mocked provider contracts, UI routes and a real LangGraph with an in-memory saver. The live flag adds three end-to-end experiments against the running agent, target, Postgres and Prometheus. Each live case checks the expected cause, compares citations with stored observations, replays PromQL at its recorded time, checks SQL logs, tests human decisions and rejects replayed decisions. The budget is 5–10 diagnostic calls and under 45 seconds to review per offline local case. Override EVAL_BUDGET_SECONDS in the test container for slower machines. These are test thresholds, not benchmark results.

The GitHub Actions workflow builds the stack from a clean checkout and runs the live suite. To run just the proof tests on a host with Python 3.12 and Pydantic v2, use `python3 -m unittest -v evals.test_policy`.

## Engineering choices

- **Evidence before action.** The model can select events, infer causes and review citations. A separate deterministic policy recomputes each proof from the cited rows and checks consistency against all retrieved rows. A single unsupported fact, inconsistent error type or competing diagnosis prevents approval. Confidence labels are categorical and uncalibrated. The current policy deliberately reports a single supported cause or abstains.
- **Bounded work.** Triage reads release data, then routes to logs, metrics or database health first. ToolNode runs the remaining independent tools in parallel. The system retries incomplete results once by default. Remote requests have timeouts. A run never waits on a human inside an HTTP request.
- **Durability.** A Postgres checkpointer owns the state. An incident snapshot and append-only node journal serve browser polling. Per-incident advisory locks prevent simultaneous resumes. One additional advisory lock serializes experiments so per-service counters remain low cardinality. Use direct Postgres sessions or a session-mode proxy for these locks.
- **Search.** Markdown is split at second-level headings. FastEmbed creates 384-dimensional BGE vectors. The score combines 80% cosine similarity with 20% normalized English text rank. Small corpora use exact scans. Measure retrieval quality and latency before adding HNSW. Runbooks provide context and never count as observed facts. After editing runbooks, rebuild the image and rerun init.
- **State and privacy.** The services keep no authoritative incident state in memory. Process counters and connection pools are disposable. Logs are emitted as structured JSON and copied into a scoped SQL table. Content hashes detect changed payloads within a run. They are not signed audit records.
- **Scope.** This is an isolated checkout lab. A real incident platform also needs alert ingestion, tenant and service isolation, operator identity, retention and redaction rules, calibrated evaluations and runbook-specific approval policies. Replace the scoped SQL log reader with a production log provider and extend the policy with reviewed proof rules for each supported failure.

[Project PDF](docs/Rehan_Agentic_AI_Incident_Diagnosis%20%281%29.pdf)

## Interview walkthrough

**Opening, about 30 seconds**

> I built a checkout incident lab to test whether an AI investigator could explain a failure using evidence I could independently verify. I can trigger a real database lock, a downstream timeout or a bad deployment. LangGraph chooses which telemetry to inspect first. Every conclusion needs traceable observations, and the investigation pauses in Postgres until an engineer decides whether to release the remediation plan.

**Live demo, about four minutes**

| Time | What to show | Point to explain |
|---|---|---|
| 0:00–0:45 | Launch pool exhaustion with the generic alert. Open the execution log. | The simulator knows the fault. The graph receives a symptom and scoped IDs. |
| 0:45–1:45 | Open the pool metric, lock sample and acquisition timeout. | A full pool alone is ambiguous. Blocker PIDs explain why connections stay busy. |
| 1:45–2:45 | Inspect a runbook match, restart the agent at the interrupt and reopen the URL. | Retrieval adds context. Durable state makes a long approval wait compatible with Cloud Run. |
| 2:45–3:30 | Reject or approve, then download the report. | A separate policy enforces evidence and prevents an unreviewed plan. |
| 3:30–4:00 | Show the live eval command and GCP mapping. | Discuss false positives, the retry budget, metric cardinality and operational cost. |

**If asked what you would improve**, describe how you would collect anonymized historical incidents, label evidence with on-call engineers, measure abstention and precision, then test multiple simultaneous faults before expanding the action boundary.

## Troubleshooting

| Symptom | Next check |
|---|---|
| Build cannot fetch the model | Allow access to PyPI, container registries and Hugging Face model files, then rebuild the agent and init images. |
| Startup waits on init | Inspect `docker compose logs init db`. A persisted database retains its original login passwords. Restore the original environment file. |
| No metric samples | Check Prometheus targets and the target logs. Ensure the container clocks agree. Run a fresh experiment after a successful scrape. |
| No confirmed cause | Open unavailable evidence, inspect timestamps and confirm the expected HTTP symptom. The policy abstains when evidence is missing. |
| Concurrent run returns 409 | Wait for current traffic to drain before starting another experiment. Pending human review does not block new experiments. |
| Model errors | Verify provider, model entitlement, JSON Schema support and credentials. Use offline mode to isolate infrastructure from inference. |

## Primary references

[LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [ToolNode](https://reference.langchain.com/python/langgraph.prebuilt/tool_node/ToolNode) · [PostgresSaver](https://reference.langchain.com/python/langgraph.checkpoint.postgres/PostgresSaver) · [pgvector](https://github.com/pgvector/pgvector) · [FastEmbed](https://qdrant.github.io/fastembed/Getting%20Started/) · [Prometheus query API](https://prometheus.io/docs/prometheus/latest/querying/api/)
