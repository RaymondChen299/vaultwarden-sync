# Vaultwarden Sync Worker

A self-hosted worker that uses the Bitwarden CLI to synchronize a cloud Bitwarden account and a local Vaultwarden account.

## Relationship to bitwarden-portal

This project was informed by the use case and high-level workflow described by [Reaper0x1/bitwarden-portal](https://github.com/Reaper0x1/bitwarden-portal), particularly the cloud Bitwarden to self-hosted Vaultwarden scenario and its use of the Bitwarden CLI for account access.

**No source code from bitwarden-portal has been copied, translated, or adapted into this repository.** The implementations are materially different: bitwarden-portal exports an encrypted JSON backup, clears the destination vault, and imports that backup. This worker instead reconciles individual records through the CLI's list/create/edit/restore/delete commands, maintains a persistent keyed change baseline, and watches local Vaultwarden cipher metadata. The upstream repository's default branch contains no LICENSE file in its repository tree (checked 2026-12-07), so this project does not assume permission to reuse or redistribute its source code.

An earlier revision of this project's Dockerfile used the `reaper0x1/bitwarden-portal` image as its base. That image dependency has now been removed. The current Dockerfile starts from the official Node Alpine image and installs the runtime dependencies directly; it no longer inherits the bitwarden-portal image or its shell script.

The `@bitwarden/cli` package is a separate third-party dependency, licensed under GPL v3 in the pinned version's upstream source. It is invoked as a separate command-line process and is not relicensed under this repository's MIT license. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) and the accompanying [GPL-3.0 license text](LICENSES/GPL-3.0.txt).

## License

Original application code and documentation in this repository are licensed under the MIT License; see [LICENSE](LICENSE). This license does not replace or supersede the licenses of dependencies, base-image components, or other third-party software. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## Persistent CLI authentication and session lifecycle

The worker maintains two separate Bitwarden CLI application-data profiles under the existing persistent sync-state directory:

```text
/app/backups/sync-state/cli-profiles/
├── cloud/
└── local/
```

This uses the CLI-supported `BITWARDENCLI_APPDATA_DIR` mechanism for multiple accounts. The profiles persist across worker processes, so their device identifiers and authenticated account states are reused. A fresh installation should generate at most one initial new-device registration per account; subsequent sync runs should reuse those same device identities.

Each reconciliation performs the following sequence for **both** accounts:

1. Read `bw status` using that account's saved profile.
2. Run `bw login --apikey` only if the CLI reports `unauthenticated`. If the saved profile points to a different server or account, stop instead of silently reusing or overwriting it.
3. Run `bw unlock --passwordenv BW_PASSWORD` to create a process-local `BW_SESSION`.
4. Run `bw sync` to pull the newest server-side vault data **before listing items or folders**.
5. Read/reconcile records through Bitwarden CLI commands. CLI create/edit/delete operations push changes to the corresponding server.
6. Run `bw lock` and discard the in-memory session key when the process finishes. The worker does not run `bw logout` and does not delete either CLI profile.

The distinction is important: the login/device profile persists, but the decrypted-vault session key does not persist across processes. The master password is therefore still used to unlock each run, and the worker locks the vault again at the end of that run. The profiles contain authentication/device state and must be protected. They live inside the already-required persistent `/app/backups/sync-state` mount, so no additional volume is needed. Do not delete `cli-profiles` during ordinary upgrades.

### Authentication lifetime

API-key authentication uses the OAuth2 `client_credentials` flow. Bitwarden's public CLI documentation does not promise a fixed, indefinite lifetime for a saved CLI API-key login. API access-token expiry is separate from the CLI's local unlock session. The worker keeps the profile and checks its status on each run rather than assuming an unlimited session lifetime. Rotating a personal API key invalidates active sessions, so update the matching deployment secret if it is rotated.

For Vaultwarden, the current upstream source (checked 2026-12-07) sets the default user access-token validity to **2 hours**. Its personal API-key login response does not include a refresh token; the Vaultwarden source notes that the CLI repeats the `client_credentials` login flow when that token expires. This is the server access-token lifetime, not the persistent device-profile lifetime or the CLI's unlocked-vault session. A deployed Vaultwarden release or fork may use a different version or modified defaults.

## Synchronization behavior

- On worker startup, the worker fingerprints local cipher metadata using a read-only SQLite connection, then performs a startup reconciliation.
- It watches the Vaultwarden database directory for changes. After a three-second debounce, it compares the cipher metadata fingerprint and starts a sync when it changed. The fingerprint includes cipher UUID, `updated_at`, and `deleted_at`; it does not read cipher contents from SQLite.
- It also reconciles both accounts every four hours, so cloud-side changes are found even when no local database event occurs.
- Before reading data, each account's CLI profile runs `bw sync` to pull the server-side vault snapshot. Synchronization then uses the authenticated CLI API to create, edit, restore, or soft-delete records.
- A successful sync that writes to local Vaultwarden also changes its SQLite metadata and therefore creates inotify events. To prevent a loop, the worker allows at most one coalesced follow-up per trigger, then advances the watched fingerprint. Queued events from the worker's own writes compare equal to the saved baseline and are ignored. Failed runs enter a five-minute retry backoff; events during that window do not start recursive retries.
- The CLI retrieves active items and Trash items from both accounts. Newly changed records are synchronized both ways; if both copies changed since the recorded baseline, the local copy wins. The worker may create, edit, restore, or soft-delete items to bring the other account into agreement. Trash state is synchronized as part of the record state.
- The first cloud-first bootstrap is a special operation: it treats cloud data as authoritative for unambiguous matches and can overwrite/soft-delete local-only records. Back up both accounts before bootstrap and preview the plan first. Do not repeat bootstrap as a routine sync.
- A persistent state file tracks account record IDs, trash/active status, and keyed content fingerprints. It does not store the item payloads. A local random HMAC key is generated in the persistent sync-state directory.

## Requirements

- Docker Engine and Docker Compose v2.
- Reachability from the worker to both the Bitwarden cloud server and the Vaultwarden server.
- A dedicated Bitwarden CLI API key/client ID and client secret for each account, plus each account's master password. The accounts must permit the operations listed in [ACCESS.md](ACCESS.md).
- A read-only mount of the local Vaultwarden database directory at `/vaultwarden-data` for change detection.
- A read-write persistent mount at `/app/backups/sync-state` for the lock, baseline, health status, and HMAC key. Preserve this data across container replacement.

This repository does not include a deployment-specific `compose.yaml`; add the image to your existing Compose project. The Docker image starts `sync_worker.py` by default and includes a health check. The service must:

- Bind-mount the **directory containing** `db.sqlite3` to `/vaultwarden-data:ro`. Do not mount the database read-write.
- Bind-mount a persistent, read-write host directory to `/app/backups/sync-state`. This one mount contains the lock, HMAC baseline, health state, and both persistent CLI profiles.
- Provide the Cloud and Local environment variables listed below.
- Keep the Vaultwarden service reachable at `LOCAL_SERVER` from inside the worker container. A Compose `depends_on: condition: service_healthy` can be used when both services are in the same Compose project and Vaultwarden has a health check.
- Do not bind-mount the Python source over `/app`.

The first container start with an empty state directory is expected to be unhealthy until the one-time cloud-first bootstrap has been reviewed and applied. The CLI profiles are created in that same persistent state directory and must remain there across image updates.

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

GitHub Actions builds on pull requests without publishing. A push to `main` or a version tag publishes the `latest`, branch/version, and commit-SHA tags to `${DOCKERHUB_USERNAME}/vaultwarden-sync`, then synchronizes this README to the Docker Hub Overview.

Set `DOCKERHUB_USERNAME` as a GitHub repository variable or secret and `DOCKERHUB_TOKEN` as a repository secret. The Docker Hub personal access token needs permission to push the image and update the repository overview. Application credentials are never used in the build or publish workflow.

## Security and limitations

- The two Bitwarden-compatible API credentials and master passwords grant broad access to both vaults. See [ACCESS.md](ACCESS.md) for the exact access boundary and data flow.
- The local Vaultwarden database mount is read-only. It is used only to detect cipher metadata changes; actual synchronization reads and writes vault items through the Bitwarden CLI APIs.
- Vault item contents pass through the CLI process and the worker's memory while syncing. Protect the NAS, Docker socket, container logs, environment file, and persistent sync-state directory as sensitive systems.
- The worker does not perform a cryptographic comparison of server-side encrypted blobs. It uses the Bitwarden CLI's decrypted item representations to compute keyed fingerprints and compare changes.
- Keep independent encrypted backups. This synchronization tool is not a backup system and does not guarantee recovery from account deletion, provider failure, software defects, or incorrect configuration.

## AI assistance and disclaimer

This is a personal project developed with assistance from OpenAI Codex, an AI coding assistant. AI-generated or AI-edited code and documentation can contain errors. The maintainer is responsible for review, testing, deployment decisions, and incident response. This project is not an official Bitwarden or Vaultwarden product and is not endorsed by Bitwarden, Vaultwarden, or OpenAI. It is provided as-is, without warranty. Test with non-critical data first and keep independent backups.
