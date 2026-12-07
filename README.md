# Vaultwarden Sync Worker

A private, self-hosted worker that uses the Bitwarden CLI to synchronize a cloud Bitwarden account and a local Vaultwarden account.

## Relationship to bitwarden-portal

This project was developed after evaluating [Reaper0x1/bitwarden-portal](https://github.com/Reaper0x1/bitwarden-portal). That project informed the choice of the Bitwarden CLI as the supported interface for authenticating to Bitwarden-compatible servers and exchanging vault data, and provided a useful reference for the two-account cloud-to-self-hosted deployment scenario.

**This repository does not copy or adapt the bitwarden-portal shell script.** Its synchronization engine is a separate implementation in Python. It uses the CLI's list/create/edit/restore/delete operations to reconcile records between accounts, tracks changes with keyed fingerprints, and watches local Vaultwarden cipher metadata. It does not reproduce bitwarden-portal's encrypted JSON export, destination purge, and bulk import workflow.

The implementation was informed by the general use case and workflow described by bitwarden-portal, and by its use of the Bitwarden CLI to authenticate to Bitwarden-compatible servers. This is architectural and product-level inspiration only: **no source code from bitwarden-portal has been copied, translated, or adapted into this repository**. The upstream script exports an encrypted JSON backup, clears the destination vault, and imports the backup; this project instead reconciles individual records through the CLI's list/create/edit/restore/delete commands, keeps a persistent keyed change baseline, and watches local cipher metadata. The upstream repository's default branch has no LICENSE file in its repository tree (checked 2026-12-07), so this project does not assume permission to copy or redistribute its source.

An earlier version of this project's Dockerfile used `reaper0x1/bitwarden-portal` as a base image. That dependency has been removed. The current Dockerfile starts from the official Node Alpine image and installs the required runtime dependencies directly; it does not inherit the bitwarden-portal image or package its shell script.

The separately installed `@bitwarden/cli` dependency is distributed under Bitwarden's GPL v3 license. It is invoked as a separate command-line process and is not relicensed under this repository's MIT license. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) and the accompanying [GPL-3.0 license text](LICENSES/GPL-3.0.txt).

## License

Original application code and documentation in this repository are licensed under the MIT License; see [LICENSE](LICENSE). This license does not replace or supersede the licenses of dependencies, base-image components, or other third-party software. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## Synchronization behavior

- On worker startup, the worker fingerprints local cipher metadata using a read-only SQLite connection, then performs a startup reconciliation.
- It watches the Vaultwarden database directory for changes. After a three-second debounce, it compares the cipher metadata fingerprint and starts a sync when it changed. The fingerprint includes cipher UUID, `updated_at`, and `deleted_at`; it does not read cipher contents from SQLite.
- It also reconciles both accounts every four hours, so cloud-side changes are found even when no local database event occurs.
- The CLI retrieves active items and Trash items from both accounts. Newly changed records are synchronized both ways; if both copies changed since the recorded baseline, the local copy wins. The worker may create, edit, restore, or soft-delete items to bring the other account into agreement. Trash state is synchronized as part of the record state.
- The first cloud-first bootstrap is a special operation: it treats cloud data as authoritative for unambiguous matches and can overwrite/soft-delete local-only records. Back up both accounts before bootstrap and preview the plan first. Do not repeat bootstrap as a routine sync.
- A persistent state file tracks account record IDs, trash/active status, and keyed content fingerprints. It does not store the item payloads. A local random HMAC key is generated in the persistent sync-state directory.

## Requirements

- Docker Engine and Docker Compose v2.
- Reachability from the worker to both the Bitwarden cloud server and the Vaultwarden server.
- A dedicated Bitwarden CLI API key/client ID and client secret for each account, plus each account's master password. The accounts must permit the operations listed in [ACCESS.md](ACCESS.md).
- A read-only mount of the local Vaultwarden database directory at `/vaultwarden-data` for change detection.
- A read-write persistent mount at `/app/backups/sync-state` for the lock, baseline, health status, and HMAC key. Preserve this data across container replacement.

Use the repository's Compose service as the deployment reference. It should depend on Vaultwarden being healthy, preserve the worker health check, and mount only the data directories described above. Do not bind-mount the Python source over `/app`.

## Runtime environment variables

Copy `.env.example` to the deployment's `.env` file, fill it in, and restrict its permissions (for example, `chmod 600 .env`). All credentials are runtime-only and are not Docker build arguments. Docker administrators can still inspect container environment variables, so protect the NAS Docker control plane and the `.env` file.

| Variable | Required | Purpose |
| --- | --- | --- |
| `CLOUD_CLIENT_ID` | Yes, secret | Bitwarden CLI API client ID for the source/cloud account. |
| `CLOUD_CLIENT_SECRET` | Yes, secret | API client secret for the source/cloud account. |
| `CLOUD_PASSWORD` | Yes, secret | Master password used by the CLI to unlock the source/cloud account. Treat as full vault access. |
| `CLOUD_SERVER` | Yes | Bitwarden server URL for the source account, such as the official cloud endpoint. This determines which server receives the cloud credentials. |
| `CLOUD_ACCOUNT` | Yes | Account email/username used by the CLI to log in to the source/cloud account. |
| `LOCAL_CLIENT_ID` | Yes, secret | Bitwarden CLI API client ID for the destination/local Vaultwarden account. |
| `LOCAL_CLIENT_SECRET` | Yes, secret | Bitwarden CLI API client secret for the destination/local account. |
| `LOCAL_PASSWORD` | Yes, secret | Master password used by the CLI to unlock the destination/local account. Treat as full vault access. |
| `LOCAL_SERVER` | Yes | URL of the local Vaultwarden server. Use the address reachable from the container, not necessarily the browser-facing URL. |
| `LOCAL_ACCOUNT` | Yes | Account email/username used by the CLI to log in to the destination/local account. |

Keep real credentials out of `.env.example`, Git, Docker build arguments, image labels, logs, and shell command lines. Rotate both accounts' API credentials and passwords if they are exposed.

## Initial setup and operations

Before using the worker, make an independent backup of both account data and preserve the local Vaultwarden database. The cloud-first bootstrap is not reversible by this tool.

If initializing a new sync-state directory, first stop the worker to avoid a race with its automatic startup/poll cycle. Run the preview as a one-off container with the same Compose environment and mounts:

```sh
docker compose stop vaultwarden-sync
docker compose run --rm --no-deps vaultwarden-sync python /app/sync.py bootstrap --dry-run
```

Review the counts. If the plan is correct, run it once:

```sh
docker compose run --rm --no-deps vaultwarden-sync python /app/sync.py bootstrap
docker compose up -d vaultwarden-sync
```

After the baseline exists, the worker runs automatically. For a read-only preview of a normal reconciliation, use a one-off container. A concurrent sync may be skipped by the worker lock:

```sh
docker compose run --rm --no-deps vaultwarden-sync python /app/sync.py once --dry-run
```

Useful checks that do not print environment variables:

```sh
docker compose ps
docker compose logs --since=30m vaultwarden-sync
docker compose exec vaultwarden-sync python /app/sync_worker.py --health
```

If local records have been restored from a backup or IDs changed and the state baseline must be recalculated, stop the worker first. The `rebase` command only refreshes known comparison signatures; it does not copy item content. Preview it before applying, then start the worker again:

```sh
docker compose stop vaultwarden-sync
docker compose run --rm --no-deps vaultwarden-sync python /app/sync.py rebase --dry-run
docker compose run --rm --no-deps vaultwarden-sync python /app/sync.py rebase
docker compose up -d vaultwarden-sync
```

Do not delete `/app/backups/sync-state` during a routine image update. Losing it discards the change baseline and may require a new bootstrap.

## Build, publish, and Docker Hub Overview

GitHub Actions builds on pull requests without publishing. A push to `main` or a version tag publishes `qqpp4130/vaultwarden-sync:latest` and a commit-SHA tag, then synchronizes this README to the Docker Hub Overview.

Set `DOCKERHUB_USERNAME` as a GitHub repository variable or secret and `DOCKERHUB_TOKEN` as a repository secret. The Docker Hub personal access token needs permission to push the image and update the repository overview. Application credentials are never used in the build or publish workflow.

## Security and limitations

- The two Bitwarden-compatible API credentials and master passwords grant broad access to both vaults. See [ACCESS.md](ACCESS.md) for the exact access boundary and data flow.
- The local Vaultwarden database mount is read-only. It is used only to detect cipher metadata changes; actual synchronization reads and writes vault items through the Bitwarden CLI APIs.
- Vault item contents pass through the CLI process and the worker's memory while syncing. Protect the NAS, Docker socket, container logs, environment file, and persistent sync-state directory as sensitive systems.
- The worker does not perform a cryptographic comparison of server-side encrypted blobs. It uses the Bitwarden CLI's decrypted item representations to compute keyed fingerprints and compare changes.
- Keep independent encrypted backups. This synchronization tool is not a backup system and does not guarantee recovery from account deletion, provider failure, software defects, or incorrect configuration.

## AI assistance and disclaimer

This is a personal project developed with assistance from OpenAI Codex, an AI coding assistant. AI-generated or AI-edited code and documentation can contain errors. The maintainer is responsible for review, testing, deployment decisions, and incident response. This project is not an official Bitwarden or Vaultwarden product and is not endorsed by Bitwarden, Vaultwarden, or OpenAI. It is provided as-is, without warranty. Test with non-critical data first and keep independent backups.
