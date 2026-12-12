#!/usr/bin/env bash
# Use only in a dedicated, billing-enabled lab project. No public endpoints.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${PROJECT:?Set PROJECT to the dedicated project ID}"
REGION=${REGION:-us-central1}
TAG=${TAG:-$(date -u +%Y%m%d%H%M%S)}
CHAOS=${ENABLE_CHAOS:-false}
PROVIDER=${LLM_PROVIDER:-offline}
BASE="$REGION-docker.pkg.dev/$PROJECT/signalroom"
INSTANCE="$PROJECT:$REGION:sr-db"
ACCOUNT="@$PROJECT.iam.gserviceaccount.com"
export CLOUDSDK_CORE_PROJECT="$PROJECT" CLOUDSDK_CORE_DISABLE_PROMPTS=1
if [[ "$PROVIDER" != offline && -z "${LLM_MODEL:-}" ]]; then
  echo "LLM_MODEL is required for remote inference" >&2
  exit 2
fi
gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com \
  monitoring.googleapis.com iam.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com
if [[ "$PROVIDER" == vertex ]]; then gcloud services enable aiplatform.googleapis.com; fi

grant_project() {
  gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:sr-$1$ACCOUNT" \
    --role="roles/$2" --condition=None >/dev/null
}
grant_secret() {
  gcloud secrets add-iam-policy-binding "sr-$1" --member="serviceAccount:sr-$2$ACCOUNT" \
    --role=roles/secretmanager.secretAccessor >/dev/null
}
for role in target agent ui init; do
  gcloud iam service-accounts describe "sr-$role$ACCOUNT" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "sr-$role"
done
for role in target agent init; do grant_project "$role" cloudsql.client; done
grant_project target monitoring.metricWriter
grant_project agent monitoring.viewer
if [[ "$PROVIDER" == vertex ]]; then grant_project agent aiplatform.user; fi
gcloud artifacts repositories describe signalroom --location="$REGION" >/dev/null 2>&1 ||
  gcloud artifacts repositories create signalroom --repository-format=docker --location="$REGION"
gcloud builds submit . --config deploy/gcp/cloudbuild.yaml --substitutions="_BASE=$BASE,_TAG=$TAG" --timeout=1800s

if ! gcloud sql instances describe sr-db >/dev/null 2>&1; then
  gcloud sql instances create sr-db --region="$REGION" --database-version=POSTGRES_16 \
    --edition=ENTERPRISE --tier=db-custom-1-3840 --storage-type=SSD --storage-size=10GB \
    --backup-start-time=04:00 --enable-point-in-time-recovery --database-flags=pg_stat_statements.track=all
fi
gcloud sql databases describe signalroom --instance=sr-db >/dev/null 2>&1 ||
  gcloud sql databases create signalroom --instance=sr-db
# Create each credential once. Never rotate an existing login implicitly.
if ! gcloud secrets describe sr-admin >/dev/null 2>&1; then
  password="$(openssl rand -hex 24)"
  gcloud sql users create investigator --instance=sr-db --password="$password"
  printf 'postgresql://investigator:%s@/signalroom?host=/cloudsql/%s' "$password" "$INSTANCE" |
    gcloud secrets create sr-admin --data-file=- --replication-policy=automatic
  unset password
fi
for role in analyst checkout; do
  if ! gcloud secrets describe "sr-$role" >/dev/null 2>&1; then
    printf 'postgresql://%s:%s@/signalroom?host=/cloudsql/%s' "$role" "$(openssl rand -hex 24)" "$INSTANCE" |
      gcloud secrets create "sr-$role" --data-file=- --replication-policy=automatic
  fi
done
if ! gcloud secrets describe sr-token >/dev/null 2>&1; then
  printf '%s' "$(openssl rand -hex 32)" | gcloud secrets create sr-token --data-file=- --replication-policy=automatic
fi
for name in admin analyst checkout token; do grant_secret "$name" init; done
for role in agent ui target; do grant_secret token "$role"; done
grant_secret checkout target
grant_secret analyst agent
agent_secrets="INTERNAL_TOKEN=sr-token:latest,DATABASE_URL=sr-analyst:latest"
if [[ "$PROVIDER" == openai ]]; then
  grant_secret llm-key agent
  agent_secrets="$agent_secrets,LLM_API_KEY=sr-llm-key:latest"
fi
gcloud run jobs deploy sr-init --image="$BASE/agent:$TAG" --region="$REGION" \
  --service-account="sr-init$ACCOUNT" --set-cloudsql-instances="$INSTANCE" --memory=2Gi \
  --set-secrets="DATABASE_URL=sr-admin:latest,INTERNAL_TOKEN=sr-token:latest,ANALYST_URL=sr-analyst:latest,CHECKOUT_URL=sr-checkout:latest" \
  --command=python --args=-m,agent.bootstrap --max-retries=0 --execute-now --wait
shared=(--region="$REGION" --no-allow-unauthenticated --timeout=600 --concurrency=24)
probe="httpGet.path=/healthz,httpGet.port=8080,periodSeconds=5,timeoutSeconds=4,failureThreshold=24"
gcloud run deploy sr-target "${shared[@]}" --service-account="sr-target$ACCOUNT" \
  --set-cloudsql-instances="$INSTANCE" --max-instances=1 --min-instances=1 --no-cpu-throttling \
  --container=app --image="$BASE/target:$TAG" --port=8080 --startup-probe="$probe" \
  --set-env-vars="ENABLE_CHAOS=$CHAOS" --set-secrets="DATABASE_URL=sr-checkout:latest,INTERNAL_TOKEN=sr-token:latest" \
  --container=collector --depends-on=app \
  --image=us-docker.pkg.dev/cloud-ops-agents-artifacts/cloud-run-gmp-sidecar/cloud-run-gmp-sidecar:1.2.0
service_url() {
  gcloud run services describe "sr-$1" --region="$REGION" --format='value(status.url)'
}
invoke() {
  gcloud run services add-iam-policy-binding "sr-$1" --region="$REGION" --role=roles/run.invoker \
    --member="serviceAccount:sr-$2$ACCOUNT" >/dev/null
}
invoke target agent
gcloud run deploy sr-agent "${shared[@]}" --service-account="sr-agent$ACCOUNT" \
  --image="$BASE/agent:$TAG" --memory=2Gi --max-instances=3 --startup-probe="$probe" \
  --set-cloudsql-instances="$INSTANCE" --set-secrets="$agent_secrets" \
  --set-env-vars="TARGET_URL=$(service_url target),ENABLE_CHAOS=$CHAOS,METRICS_PROVIDER=gmp,WARMUP_SECONDS=80,GCP_PROJECT=$PROJECT,GCP_LOCATION=${GCP_LOCATION:-$REGION},LLM_PROVIDER=$PROVIDER,LLM_MODEL=${LLM_MODEL:-},LLM_BASE_URL=${LLM_BASE_URL:-https://api.openai.com/v1}"
invoke agent ui
gcloud run deploy sr-ui "${shared[@]}" --service-account="sr-ui$ACCOUNT" --max-instances=3 \
  --image="$BASE/ui:$TAG" --set-secrets=INTERNAL_TOKEN=sr-token:latest \
  --set-env-vars="AGENT_URL=$(service_url agent)" --startup-probe="$probe"
echo "For a caller with roles/run.invoker: gcloud run services proxy sr-ui --project $PROJECT --region $REGION --port 8080"
