FROM python:3.12-slim

WORKDIR /app
COPY backend /app/backend
RUN pip install --no-cache-dir /app/backend
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend
ENV SHIPGATE_LLM=fake
EXPOSE 8080
CMD ["python", "-m", "uvicorn", "shipgate.main:app", "--host", "0.0.0.0", "--port", "8080"]
