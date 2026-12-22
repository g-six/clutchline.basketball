FROM python:3.11-slim AS builder
COPY requirements.txt /tmp/
RUN --mount=type=secret,id=pip_ca,target=/etc/pip-ca.pem \
    if [ -f /etc/pip-ca.pem ]; then export PIP_CERT=/etc/pip-ca.pem; fi; \
    python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM python:3.11-slim
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --chmod=755 src ./src
RUN --mount=type=bind,from=builder,source=/opt/venv,target=/build-venv \
    apt-get update && apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/* && cp -a /build-venv /opt/venv && \
    useradd --uid 10001 --create-home appuser
USER appuser
ENTRYPOINT ["python", "-m", "src.main"]
