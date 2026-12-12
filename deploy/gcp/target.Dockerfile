FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /srv
RUN useradd --create-home --uid 10001 app && mkdir /opt/models && chown app /opt/models
COPY common/requirements.txt /tmp/common.txt
COPY target_app/requirements.txt /tmp/service.txt
RUN pip install --no-cache-dir -r /tmp/common.txt -r /tmp/service.txt
COPY common common
COPY target_app target_app
USER app
CMD ["sh","-c","exec uvicorn target_app.main:app --host 0.0.0.0 --port $PORT --no-access-log"]
