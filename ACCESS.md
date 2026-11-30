# Security and Access Disclosure

This document describes the access required by `vaultwarden-sync`, the actions it performs, and the data it handles. It is intended to help an administrator make an informed deployment decision. It is not a formal security certification or audit.

## Accounts and credentials

The worker logs in to two Bitwarden-compatible servers:

1. `CLOUD_*` credentials identify the cloud source account.
2. `LOCAL_*` credentials identify the local Vaultwarden account.

For each account it requires the CLI API client ID, API client secret, account email/username, and master password. The master password unlocks the account's encrypted vault through the Bitwarden CLI. The CLI session token is kept in the child process environment while a sync is running and is not intentionally written to the persistent state directory.

These are broad account credentials, not narrowly scoped item-level grants. Assume that anyone who can read the worker's environment, inspect its processes, control its container, or read its host `.env` file can gain access to both vaults. Use dedicated accounts only if they have the necessary collections/items, protect the Docker socket and NAS administrator account, restrict `.env` to the deployment administrator, and rotate credentials after any suspected exposure.

## Read and write operations

The worker uses the `bw` CLI to:

- Configure each server endpoint and authenticate to each account.
- Unlock each vault and refresh its server state.
- Read active items, folders, and Trash items from both accounts.
- Create missing folders and vault items on the other account.
- Edit existing items when a tracked change is detected.
- Restore an item from Trash or soft-delete an item to Trash to synchronize its state.
- Create, edit, restore, or soft-delete records during a cloud-first bootstrap. Bootstrap treats the cloud as authoritative for unambiguous matches; review its dry-run and back up both accounts before applying it.

The worker does not call a Bitwarden/Vaultwarden administrative API, alter server settings, manage users, or directly modify the Vaultwarden SQLite database. The database is mounted read-only and queried only for cipher UUID, `updated_at`, and `deleted_at` metadata to detect local changes. Item content is read and changed through the authenticated Bitwarden CLI API.

## Data handling

- Vault item contents are returned by the CLI and exist transiently in process memory and CLI subprocess output while the sync runs. The worker does not intentionally log item contents.
- The persistent `state.json` stores source/destination record IDs, active/Trash/missing states, and keyed HMAC fingerprints used to detect changes. It stores no item payload. The random HMAC key is stored beside this state and must be protected with it.
- A lock file prevents concurrent sync runs. Health and fingerprint files contain operational status and local database metadata fingerprints.
- The CLI uses separate temporary profile directories under `/tmp`; the worker removes them when the sync process exits. This is best-effort cleanup, not a guaranteed secure erase of storage media.
- No cloud vault database or credential is included in the Docker image. The image build only packages the worker source and pinned runtime dependencies.

## Network access

The container needs outbound HTTPS access to both configured Bitwarden-compatible server URLs. It has no published application port. It also needs local read-only access to the Vaultwarden database directory and read-write access to the persistent sync-state directory. Limit container and host access accordingly.

## Operational safeguards

- Keep the environment file, Docker daemon/socket, sync-state directory, and host backups private to trusted administrators.
- Keep separate encrypted backups of both vaults; synchronization propagates edits and Trash state and is not a backup/rollback mechanism.
- Run `bootstrap --dry-run` before the one-time cloud-first bootstrap. Bootstrap can overwrite/soft-delete local records.
- Preserve the sync-state volume through upgrades. If it is lost, stop and review the bootstrap plan before reinitializing.
- Review source changes and image provenance before updating production. The default `latest` tag is mutable; pin a commit-SHA tag or digest when reproducible deployment is required.

## Disclosure

This project was developed with assistance from OpenAI Codex. The disclosure above describes intended behavior based on the source code; it is not a guarantee that the software is defect-free. Review the code and test against non-critical vault data before relying on it. The project is not affiliated with or endorsed by Bitwarden, Vaultwarden, or OpenAI.
