FROM python:3.12-slim

WORKDIR /app
COPY backend /app/backend
COPY config /app/config
COPY fixtures /app/fixtures
RUN pip install --no-cache-dir /app/backend
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend
ENV SHIPGATE_LLM=fake
EXPOSE 8080
CMD ["sh", "-c", "python -m uvicorn shipgate.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
