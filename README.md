# Vaultwarden Sync Worker

This image contains the custom Bitwarden-compatible sync worker and its command-line sync program. The worker watches the local Vaultwarden database metadata, syncs changes including the trash, and retains the existing periodic reconciliation behavior.

## Build and publish

Add a repository variable named `DOCKERHUB_USERNAME` and a repository secret named `DOCKERHUB_TOKEN`. Push to `main` to publish `DOCKERHUB_USERNAME/vaultwarden-sync:latest`. Pull requests build without publishing.

The workflow builds the image on GitHub-hosted runners. It does not copy Vaultwarden databases, backups, or credentials into the build context.

## Runtime configuration

Copy `.env.example` to the NAS runtime environment file and fill the cloud and local Bitwarden CLI credentials there. Keep the populated file outside Git. The values are read only when the container runs and are not baked into the image.

Continue to mount the Vaultwarden database directory read-only for fingerprinting and the existing backup/sync-state directory read-write. Do not bind-mount `sync.py` or `sync_worker.py`; both are included in the image. Preserve the service health check and its dependency on the Vaultwarden service being healthy.

## Data protection

The image contains application code only. `.gitignore` and `.dockerignore` exclude environment files, secrets, databases, backups, logs, caches, and local state. The Dockerfile pins the existing base image by digest and installs the Bitwarden CLI at the version used by the current deployment.
