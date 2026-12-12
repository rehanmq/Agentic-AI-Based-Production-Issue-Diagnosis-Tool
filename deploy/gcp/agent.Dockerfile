FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 ca-certificates && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 app && mkdir /opt/models && chown app /opt/models
COPY common/requirements.txt /tmp/common.txt
COPY agent/requirements.txt /tmp/service.txt
RUN pip install --no-cache-dir -r /tmp/common.txt -r /tmp/service.txt
COPY common common
COPY agent agent
USER app
COPY chaos chaos
COPY db/schema.sql db/schema.sql
COPY runbooks runbooks
COPY evals evals
COPY ui ui
ENV FASTEMBED_CACHE_PATH=/opt/models HF_HUB_DISABLE_TELEMETRY=1
RUN python -c "from agent.rag import encoder; encoder()"
ENV HF_HUB_OFFLINE=1
CMD ["sh","-c","exec uvicorn agent.main:app --host 0.0.0.0 --port $PORT --no-access-log"]
