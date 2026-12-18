# Third-party software and models

AurumAI's project-owned source is licensed under AGPL-3.0-only. This does not
relicense dependencies, independently deployed services, or downloaded models.

## Application dependencies

`release/dependencies.json` inventories exact versions from the seven Python
lockfiles and three npm lockfiles. Each record carries its declared license,
lockfile and evidence hash. This inventory includes build/test dependencies;
membership does not imply that a library is included in a runtime container.

Dependency installers obtain upstream distributions and their license files.
Keep those files when redistributing a built image or a vendored distribution.
Do not replace upstream copyright notices with AurumAI attribution. The package's
own notice is authoritative when metadata abbreviates or omits a license.

The npm package `khroma` omits the license field in its package metadata; its
distributed `license` file contains the MIT grant and original copyright notice.

## Independent container services

Compose and Helm connect to independent infrastructure. PostgreSQL/pgvector,
Keycloak, Temporal, ClickHouse, SILO (the PGSTY community fork of MinIO, AGPL-3.0-or-later,
from `pgsty/silo`; not affiliated with MinIO, Inc.), Langfuse, etcd, Milvus, Bifrost, SearXNG and
Infinity are not relicensed by AurumAI. Their component licenses and image-layer
notices apply independently; an image can contain multiple differently licensed
components. Application-image publication requires its own image/SBOM review.

Redis licensing depends on its release series. Redis 7.2 and earlier use
BSD-3-Clause; Redis 7.4 through 7.8 use RSALv2/SSPLv1; Redis 8 adds AGPLv3 as an
available option. See the [upstream licensing history](https://redis.io/legal/licenses/).
Review the exact image used by a deployment rather than inferring its license
from the product name or a floating major tag.

## Downloaded models and optional services

Embedding, reranking, document parsing and LLM providers can obtain separately
licensed model weights or call services with their own terms. Verify the exact
model revision and upstream model card before distributing weights or offering
a hosted deployment. Provider API credentials and account IDs are supplied by
the operator and are not part of this source release.

## Source assets

Preserve notices for third-party icons, fonts, generated bundles and sample skill
dependencies. Sample skill ZIPs are reproducible source bundles, not an exception
to license or secret review. AurumAI does not publish its private design-tool
cache, internal review history, or operator recovery records.

The `hermes-sandbox` image installs the `hsr` binary of
[tsrman/hermes-rs](https://github.com/tsrman/hermes-rs) (MIT, with Nous Research's
copyright notice), from its release archive, verified by hash, with its LICENSE, and
keeps the bundled skills and LICENSE of Hermes Agent (MIT, Nous Research) from its
release's source archive on GitHub, verified by hash. The binary statically links
third-party Rust crates and other components under their own licenses. Built with
`HERMES_RUNTIME=hermes`, the image runs instead Hermes Agent's source tree, with its
LICENSE. In both variants the image installs Hermes Agent's dependencies from PyPI,
pinned by hash in `hermes-sandbox/requirements.txt`; their installed distributions
carry their own license files. All of them are under permissive licenses (MIT, BSD,
Apache-2.0, ISC, PSF) except `certifi` and `pathspec` (MPL-2.0).
The variant built from `hermes-sandbox/Dockerfile.minimal` compiles `hsr` from its source
archive with its embedded RustPython (MIT, with the other crates in hsr's `Cargo.lock` under
their own licenses) and installs no Python, Node.js or browser; it holds Debian's `bash`, `curl`,
`git` and CA certificates, and Hermes Agent's bundled skills and LICENSE as above.
`hermes-sandbox/relay`, the Rust relay (AGPL-3.0-only, like the rest), links the crates
in its `Cargo.lock` (base64, libc, rusqlite with its bundled SQLite (public domain), serde_json,
sha2 and what they need): MIT or
Apache-2.0 (also Zlib for foldhash, Unlicense for memchr, Unicode-3.0 for
unicode-ident); each is built from crates.io, whose checksums `--locked` verifies.
The data libraries in `hermes-sandbox/requirements-data.txt` (matplotlib,
pandas, openpyxl, python-pptx, python-docx, pypdf, numpy and what they need) are
permissive as well: the Matplotlib license (PSF-based), BSD, MIT. lxml's wheels
bundle libxml2 and libxslt (MIT). Playwright is Apache-2.0. The image also installs
Node.js (MIT; its binary bundles OpenSSL, ICU, V8 and libuv under their own
permissive licenses, listed in its LICENSE) from the official release, verified by
hash, and Debian's Chromium headless shell (BSD-3-Clause with the licenses of its components,
recorded in the package's copyright file) with the DejaVu and Liberation fonts. Matplotlib bundles the DejaVu (Bitstream
Vera license) and STIX (SIL Open Font License) fonts, and numpy's wheels bundle
OpenBLAS (BSD) and the GCC Fortran runtime (GPL-3.0 with the GCC Runtime Library
Exception); each distribution carries these licenses.

The vendored Temporal setup/namespace/dynamic-configuration samples retain their
MIT license and original Temporal Technologies copyright. See
[the file-specific notice](temporal/THIRD_PARTY_NOTICES.md).
