FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    EXECUTION_TIMEOUT_SEC=5 \
    MEMORY_LIMIT_MB=512 \
    MAX_CONCURRENT_EXECUTIONS=2 \
    MODELS_DIR=/var/lib/modelflow/models \
    PORT=8000

# Create dedicated unprivileged user/group (UID/GID 10001)
RUN groupadd --system --gid 10001 modelflow && \
    useradd --system --uid 10001 --gid modelflow --no-create-home --shell /usr/sbin/nologin modelflow && \
    mkdir -p /app/backend /app/modelflow_sdk /var/lib/modelflow/models && \
    chown -R root:root /app && \
    chown -R modelflow:modelflow /var/lib/modelflow/models && \
    chmod 0750 /var/lib/modelflow/models

WORKDIR /app

COPY --chown=root:root backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY --chown=root:root modelflow_sdk /app/modelflow_sdk
COPY --chown=root:root backend /app/backend

# Application code is read-only to the unprivileged runtime user
RUN chmod -R a+rX,a-w /app/backend /app/modelflow_sdk

USER 10001:10001

EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-server-header"]
