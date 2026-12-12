FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /srv
RUN useradd --create-home --uid 10001 app && mkdir /opt/models && chown app /opt/models
COPY common/requirements.txt /tmp/common.txt
RUN pip install --no-cache-dir -r /tmp/common.txt
COPY common common
COPY ui ui
USER app
CMD ["sh","-c","exec uvicorn ui.main:app --host 0.0.0.0 --port $PORT --no-access-log"]
