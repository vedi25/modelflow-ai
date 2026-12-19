FROM python:3.11-slim

WORKDIR /app

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY modelflow_sdk /app/modelflow_sdk
COPY backend /app/backend

ENV EXECUTION_TIMEOUT_SEC=5
ENV MEMORY_LIMIT_MB=512

EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
