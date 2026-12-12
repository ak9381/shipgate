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
# The one-line laptop installer (/install.sh, /install.ps1) serves these exact bytes, with a SHA-256 manifest.
COPY cli/shipgate.py /app/cli/shipgate.py
COPY scripts/shipgate_connect.py /app/scripts/shipgate_connect.py
COPY packages/install-guard/package.json /app/packages/install-guard/package.json
COPY packages/install-guard/bin /app/packages/install-guard/bin
COPY packages/install-guard/lib /app/packages/install-guard/lib
COPY examples/github-actions/ship-gate-release.yml /app/examples/github-actions/ship-gate-release.yml
COPY installer /app/installer
COPY --from=console /console/dist /app/packages/web-console/dist
# The gemini extra (google-genai) is needed for the Live relay. It is only used when the flags turn it on.
# The adk extra (google-adk, Apache-2.0) runs the investigator's tool step in Gemini mode. Fake mode never imports it.
# The audit extra (google-cloud-logging) is only used when SHIPGATE_AUDIT_SINK=cloud-logging.
# The state extra (google-cloud-firestore) is only used when SHIPGATE_STATE=firestore.
# Install the exact versions in uv.lock. A plain pip install took whatever was newest: on 4 Dec 2026 at 17:20 UTC
# opentelemetry-api 1.46.0 came out, broke FastAPI's telemetry hook, and the next build answered 500 to everything.
RUN pip install --no-cache-dir uv==0.13.1 \
 && cd /app/backend \
 && uv export --frozen --no-hashes --no-dev --extra gemini --extra adk --extra audit --extra state --no-emit-project -o /tmp/requirements.txt \
 && pip install --no-cache-dir -r /tmp/requirements.txt \
 && pip install --no-cache-dir --no-deps /app/backend \
 && rm /tmp/requirements.txt
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend
ENV SHIPGATE_LLM=fake
ENV SHIPGATE_CONSOLE_DIST=/app/packages/web-console/dist
EXPOSE 8080
# Open WebSockets (console, phone, Live) kept uvicorn alive after SIGTERM; give them 5 s, then exit.
CMD ["sh", "-c", "python -m uvicorn shipgate.main:app --host 0.0.0.0 --port ${PORT:-8080} --timeout-graceful-shutdown 5"]
