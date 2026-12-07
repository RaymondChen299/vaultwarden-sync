# Third-party notices

This file identifies the direct runtime/build components intentionally used by this project. It is not a complete software bill of materials for every transitive dependency contained in the base image or installed packages. Retain all license and copyright notices distributed with those components.

## Bitwarden CLI

- Package: `@bitwarden/cli`
- Version: `2025.9.0` (pinned in `Dockerfile`)
- License: GNU General Public License, version 3 (GPL-3.0)
- Corresponding source for the pinned release: https://github.com/bitwarden/clients/tree/cli-v2025.9.0
- License statement at that release: https://github.com/bitwarden/clients/blob/cli-v2025.9.0/LICENSE.txt
- Full license text: [LICENSES/GPL-3.0.txt](LICENSES/GPL-3.0.txt)

The pinned package metadata identifies its license as `SEE LICENSE IN LICENSE.txt`. Bitwarden's license statement says that the default license in the clients repository is GPL v3 unless a source header says otherwise; the CLI's package is outside the separately licensed `bitwarden_license` directory. The CLI is a third-party executable invoked by this worker as a separate process. This repository's MIT license does not relicense the CLI or remove obligations that apply to redistribution of the CLI.

## Runtime image and language runtimes

- Base image: `node:20.19-alpine3.20` from the official Node Docker image project: https://github.com/nodejs/docker-node
- Node.js project: https://github.com/nodejs/node
- Alpine Linux: https://www.alpinelinux.org/
- Python 3 and the SQLite shared library are installed from Alpine packages `python3` and `sqlite-libs`; the Python runtime provides the `sqlite3` module.

The base image and Alpine packages may contain additional transitive components under their own licenses. Consult the package manifests and license files shipped with the exact image version when redistributing the resulting container image.
