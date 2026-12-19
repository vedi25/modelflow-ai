FROM python:3.11-slim

WORKDIR /app
COPY . /app

RUN pip install --no-cache-dir ".[server,ml]"

EXPOSE 7860
CMD ["python", "-m", "uvicorn", "backend_main:app", "--host", "0.0.0.0", "--port", "7860"]
