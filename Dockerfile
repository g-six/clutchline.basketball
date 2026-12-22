FROM python:3.11-slim AS builder
COPY requirements.txt /tmp/
RUN --mount=type=secret,id=pip_ca,target=/etc/pip-ca.pem \
    if [ -f /etc/pip-ca.pem ]; then export PIP_CERT=/etc/pip-ca.pem; fi; \
    python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM python:3.11-slim
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --uid 10001 --create-home appuser
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chmod=755 src ./src
USER appuser
ENTRYPOINT ["python", "-m", "src.main"]
