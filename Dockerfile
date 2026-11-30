FROM reaper0x1/bitwarden-portal@sha256:a1502fa9af9537e537dc1aa6e189fd39ed8c690fd6eecbd8cb9a0ca10b26b3ea
RUN npm install --global @bitwarden/cli@2025.9.0 && bw --version

WORKDIR /app
COPY --chmod=0755 sync.py sync_worker.py /app/
