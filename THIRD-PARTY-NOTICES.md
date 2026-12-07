# Third-party notices

This file identifies the direct runtime/build components intentionally used by this project. It is not a complete software bill of materials for every transitive dependency contained in the base image or installed packages. Retain all license and copyright notices distributed with those components.

## Bitwarden CLI

- Package: `@bitwarden/cli`
- Version: `2025.9.0` (pinned in `Dockerfile`)
- License: GNU General Public License, version 3 (GPL-3.0)
- Project and corresponding source: https://github.com/bitwarden/clients/tree/cli-v2025.9.0
- License statement: https://github.com/bitwarden/clients/blob/main/LICENSE.txt
- Full license text: [LICENSES/GPL-3.0.txt](LICENSES/GPL-3.0.txt)

Bitwarden states that client application code, including the CLI, is generally covered by GPL v3 unless a source file or directory specifies another license. The CLI is a third-party executable invoked by this worker as a separate process. This repository's MIT license does not relicense the CLI or remove obligations that apply to redistribution of the CLI.

## Runtime image and language runtimes

- Base image: `node:20.19-alpine3.20` from the official Node Docker image project: https://github.com/nodejs/docker-node
- Node.js: https://github.com/nodejs/node
- Alpine Linux: https://www.alpinelinux.org/
- Python 3 and SQLite support: installed from Alpine packages `python3` and `py3-sqlite3).

The base image and Alpine packages may contain additional transitive components under their own licenses. Consult the package manifests and license files shipped with the exact image version when redistributing the resulting container image.
