# Private GCP lab

Use a dedicated, billing-enabled project with a current gcloud CLI, Bash, OpenSSL and permission to create services, service accounts, IAM bindings, secrets, builds, repositories and Cloud SQL. The deploying principal needs permission to act as the runtime identities. The project's Cloud Build identity needs permission to read the submitted source and push images to the repository. Confirm organization policies permit these resources.

**Cost warning.** Running the script provisions a persistent Cloud SQL instance, Artifact Registry images, Cloud Build jobs, managed metrics ingestion and a target with one warm instance and always-allocated CPU. Costs continue when the browser closes. Use a budget alert and a disposable project.

| Local component | Managed component |
|---|---|
| ui on localhost:8080 | Private sr-ui Cloud Run service, accessed by authenticated proxy |
| agent and chaos driver | Private sr-agent Cloud Run service, max three instances |
| target | Private sr-target Cloud Run service, one instance for reproducible pool pressure |
| Postgres 16, vector, pg_stat_statements | Cloud SQL for PostgreSQL 16 with Cloud Run Unix socket connections |
| init | sr-init Cloud Run Job that creates restricted roles, installs extensions, migrates checkpoint tables and ingests runbooks |
| Prometheus scraping every second | Google Cloud Managed Service for Prometheus sidecar scraping /metrics on port 8080. The agent queries the managed PromQL endpoint using ADC. |
| Generated environment credentials | Secret Manager secrets scoped by service account |
| JSON output and SQL evidence | Cloud Logging and scoped SQL evidence |
| Docker builds | Cloud Build plus Artifact Registry |

## Deploy

Run from the repository root after selecting the dedicated project in gcloud. Verify the printed project ID before provisioning. The script assumes that the sr-* names in this project belong exclusively to this lab.

```bash
export PROJECT="$(gcloud config get-value project)"
export REGION=us-central1
printf 'Lab project %s, region %s\n' "$PROJECT" "$REGION"
ENABLE_CHAOS=true bash deploy/gcp/deploy.sh
gcloud run services proxy sr-ui --project "$PROJECT" --region "$REGION" --port 8080
```

Open [localhost:8080](http://localhost:8080) as a principal with Cloud Run Invoker access to sr-ui. The UI obtains an ID token for sr-agent, and sr-agent obtains one for sr-target. Each hop also checks a shared internal token. No service is deployed with unauthenticated access. Keep access restricted to trusted operators. Only enable faults in this isolated lab. Without ENABLE_CHAOS=true the dashboard can review saved incidents but cannot launch a fault.

The script uses an 80-second sampling period to accommodate the default 30-second sidecar interval and ingestion delay. A second pass waits another 30 seconds. If telemetry is still missing, inspect Cloud Monitoring, sidecar output, service_name labels and monitoring permissions. Local latency budgets do not apply to GCP.

## Optional inference

For Vertex, set LLM_PROVIDER=vertex, LLM_MODEL to an available Google model name with its google/ prefix, and GCP_LOCATION to a supported location before running the deploy script. The agent uses its own service account. For an OpenAI-compatible endpoint, create the sr-llm-key secret first, set LLM_PROVIDER=openai and LLM_MODEL, then deploy. If needed, set LLM_BASE_URL to the provider's API root.

```bash
read -rs -p 'Provider API key: ' key
printf '%s' "$key" | gcloud secrets create sr-llm-key --project "$PROJECT" --replication-policy=automatic --data-file=-
unset key
```

## Operational checks

- Confirm sr-init exited successfully. Verify cloudsql.client access, the Unix socket path length and permission for the migration role to create extensions and grant pg_read_all_stats. An existing role's password is never silently reset. Rotate the matching SQL login and secret together.
- Review the active Cloud Run revisions, sidecar scrape health, resource limits and service IAM policy. For restricted networking adapt the SQL instance topology and Cloud Run egress. The lab uses Cloud SQL's managed connection path without an authorized client IP list.
- The database connection budget is 12 per agent instance, seven for the target and up to 12 during initialization. Reserve PostgreSQL capacity for maintenance and overlapping revisions. Keep the experimental target at one instance for this demo.
- To update an existing lab, rerun the script with the same project and region. Use versioned secrets and immutable image digests for controlled promotion. This script uses new timestamped tags and latest secret versions for convenience. Pin and audit dependency versions before sharing the service with a production team.
- To retire the lab, inventory the sr-ui, sr-agent and sr-target services, sr-init job, sr-db instance, signalroom images, build artifacts, secrets, IAM grants and service accounts. Export needed data before deleting any resources. Stopping the proxy alone does not stop billing.

[Cloud Run sidecar](https://docs.cloud.google.com/run/docs/monitoring-managed-prometheus-sidecar) · [Managed PromQL API](https://docs.cloud.google.com/stackdriver/docs/managed-prometheus/query-api-ui) · [Cloud SQL extensions](https://docs.cloud.google.com/sql/docs/postgres/extensions) · [Vertex-compatible endpoint](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/start/openai)
