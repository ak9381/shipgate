# Stage 1: build the web console so the API and the console share one Cloud Run URL.
FROM node:20-slim AS console
WORKDIR /console
COPY packages/web-console/package.json packages/web-console/package-lock.json ./
RUN npm ci
COPY packages/web-console/ ./
RUN npm run build

# Stage 2: the API. It serves /api, /ws, /phone, /static and the built console at "/".
FROM python:3.12-slim

WORKDIR /app
COPY backend /app/backend
COPY config /app/config
COPY fixtures /app/fixtures
COPY eval/results /app/eval/results
# Dated evidence snapshot from a recorded run (scripts/export_evidence.py). Served at /api/v1/evidence/snapshot.
COPY evidence /app/evidence
COPY --from=console /console/dist /app/packages/web-console/dist
# The gemini extra (google-genai) is needed for the Live relay. It is only used when the flags turn it on.
# The audit extra (google-cloud-logging) is only used when SHIPGATE_AUDIT_SINK=cloud-logging.
# The state extra (google-cloud-firestore) is only used when SHIPGATE_STATE=firestore.
RUN pip install --no-cache-dir "/app/backend[gemini,audit,state]"
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend
ENV SHIPGATE_LLM=fake
ENV SHIPGATE_CONSOLE_DIST=/app/packages/web-console/dist
EXPOSE 8080
# Open WebSockets (console, phone, Live) kept uvicorn alive after SIGTERM; give them 5 s, then exit.
CMD ["sh", "-c", "python -m uvicorn shipgate.main:app --host 0.0.0.0 --port ${PORT:-8080} --timeout-graceful-shutdown 5"]
