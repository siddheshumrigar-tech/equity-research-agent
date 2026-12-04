# Headless runtime for cloud servers / agent sandboxes.
#   docker build -t equity-agent .
#
# CLI (default entry point, unchanged):
#   docker run --rm -v "$PWD/output:/app/output" equity-agent --ticker TATATECH
#
# Tool server (MCP over HTTP; see README "Tool server"). Behind a TLS-terminating proxy:
#   docker run --rm -p 127.0.0.1:8765:8765 -v "$PWD/output:/app/output" -v "$PWD/cache:/app/cache" \
#     -e EQUITY_AGENT_SERVER_TOKEN="$(openssl rand -hex 32)" -e EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY=1 \
#     --entrypoint equity-agent-server equity-agent --host 0.0.0.0
# or with its own certificate: add -v "$PWD/certs:/certs:ro" and
#     --tls-cert /certs/fullchain.pem --tls-key /certs/privkey.pem  (instead of the proxy variable)
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MPLBACKEND=Agg
# LibreOffice Calc recalculates the workbook so it is saved with cached values (equity_agent/recalc.py)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-calc-nogui \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Installs the console commands `equity-agent` and `equity-agent-server` (editable: the code stays in /app, so
# output/, cache/ and config/market.json are found exactly as when running the script).
RUN pip install --no-cache-dir --no-deps -e . \
    && useradd -r -m -d /home/app -s /usr/sbin/nologin app \
    && mkdir -p /app/output /app/cache /home/app \
    && chown -R app:app /app/output /app/cache /home/app
ENV HOME=/home/app
USER app
EXPOSE 8765
ENTRYPOINT ["python", "generate_equity_report.py"]
