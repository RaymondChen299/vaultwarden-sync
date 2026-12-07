FROM node:20.19-alpine3.20

RUN apk add --no-cache ca-certificates python3 sqlite-libs \
    && python3 -c "import sqlite3; sqlite3.connect(':memory:').execute('SELECT 1').fetchone()" \
    && npm install --global @bitwarden/cli@2025.9.0 \
    && bw --version \
    && npm cache clean --force

WORKDIR /app
COPY --chmod=0755 sync.py sync_worker.py /app/

HEALTHCHECK --interval=60s --timeout=10s --start-period=45s --retries=3 CMD ["python3", "/app/sync_worker.py", "--health"]
CMD ["python3", "/app/sync_worker.py"]
