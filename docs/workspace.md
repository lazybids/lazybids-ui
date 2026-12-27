# Research workspace preview

[![Open the 24-second trailer](media/cover.jpg)](media/trailer.mp4)

The demo uses a synthetic calibration volume. Start with a separate catalogue and trusted test data. This preview has no clinical certification or independent security review.

## Choose a deployment

| Profile | Identity | Storage |
| --- | --- | --- |
| Local | Loopback operator | SQLite and local folders |
| Standalone demonstration | Included Keycloak realm | PostgreSQL on loopback |
| Institutional | Your OIDC issuer | PostgreSQL and controlled mounts |

Install the matching LazyBIDS library branch alongside this repository. Run
`npm ci` and `poetry install` from the UI root. Use one application worker
during the preview. The API and HTMX pages share one permission check.

### Local

Run `poetry run lazybids-ui`. Use 127.0.0.1:8000. The local operator has all
roles, including access to the machine's readable datasets. Never expose this
mode through a proxy, tunnel or shared development environment. The local
operator is independent of every OIDC subject.

### Standalone demonstration

Run from the UI repository with free ports 55432, 18080 and 8000.

```bash
python deploy/init.py
docker compose -f deploy/compose.yaml up -d
poetry run uvicorn lazybids_ui.main:app --env-file deploy/.env --host 127.0.0.1 --no-access-log --no-proxy-headers
```

The initializer creates a private 0600 environment file, refuses overwrites
and generates random credentials. Keep this file and the two volumes together.
Keycloak imports the realm only on first initialization. Use its local admin
console on 127.0.0.1:18080 with the operator credentials from your protected
environment file. In the lazybids realm create a test user, configure a credential
and copy the subject ID to LAZYBIDS_ADMINS in that file. Restart the Python
process. Open 127.0.0.1:8000/admin, sign in and create a project with an
explicit owner. A server administrator can also own a project if explicitly
assigned. Register a study under deploy/studies or use the ZIP uploader.

The compose file uses development settings, HTTP on loopback and Keycloak's
development database. Never expose these ports externally. Stop with
`docker compose -f deploy/compose.yaml down`. Do not delete the volumes
to perform an ordinary restart.

### Institutional integration

Start behind a same-origin HTTPS proxy with an isolated upstream and a dedicated
database. Inject the following environment settings through your secret manager.
Ensure the application cannot start with a missing OIDC configuration. Do not log
OAuth callback query strings, cookies, request bodies or authorization headers.
When running the container, explicitly configure OIDC. Local mode rejects remote
container clients. Terminate TLS at the proxy and preserve Origin. Configure
request size, rate and timeout limits at that boundary.

| Setting | Meaning |
| --- | --- |
| LAZYBIDS_MODE | oidc |
| LAZYBIDS_ORIGIN | External HTTPS origin without a trailing slash |
| LAZYBIDS_ISSUER | Trusted issuer with discovery and JWKS |
| LAZYBIDS_CLIENT_ID, LAZYBIDS_CLIENT_SECRET | Confidential browser client with exact callback at /callback |
| LAZYBIDS_AUDIENCE | Separate API audience in RS256 access tokens with sub, exp and iat |
| LAZYBIDS_SESSION_SECRET | Strong random signing key, at least 32 characters |
| LAZYBIDS_ADMINS, LAZYBIDS_AUDITORS | Space-separated subject IDs for the configured issuer |
| LAZYBIDS_DATABASE_URL | SQLAlchemy URL using postgresql+psycopg |
| LAZYBIDS_DATA_PATH | Private writable managed storage, outside web roots |
| LAZYBIDS_READ_ROOT | Separate trusted, read-only tree of linked studies |
| LAZYBIDS_MAX_ZIP_GIB | Optional extracted size cap, zero disables the extra limit |

Enforce MFA, onboarding, account removal and service-account credentials at
the institution. The web client uses PKCE and a signed HttpOnly SameSite=Lax
session, Secure on HTTPS. Browser sessions end at the earlier of ID token expiry
and 30 minutes. Sign out clears the app cookie. Provider SSO remains independent.
For notebooks register a separate public client with S256 PKCE and IPv4 loopback
redirects on dynamic ports. Allow device authorization only if needed. Use
short-lived service access tokens for pipelines. Use consistent subject IDs
across clients or grant their distinct subject IDs separately.

## Roles and operations

| Role | Additional authority |
| --- | --- |
| Viewer | Project and dataset catalogue, no file or subject data |
| Researcher | Metadata, visits, downloads, basic checks and manifest history |
| Curator | Import, retry failed downloads and capture manifests |
| Owner | Membership and catalogue removal |
| Server administrator | Create projects and name owners, monitor storage and clear the process cache |
| Auditor | Read the last 30 audit events |

Only a project owner who is also a server administrator can register or copy
a server path in shared mode. Use controlled, disjoint roots without symlinks.
An administrator can grant themselves ownership of a new project. Treat operators
and file writers as trusted. Access to an existing project requires a membership.

Use the Workspace page to grant a subject or an exact OIDC groups claim value
access for a number of days. Zero means ongoing. Choose revoke to remove that
grant. The most permissive unexpired matching grant wins. Database grants are
checked on every request. Identity provider group changes require fresh claims.
A download in progress and an already delivered file cannot be recalled.

Use /healthz for a database probe. The workspace reports storage, cache and
visible imports. A failed managed OpenNeuro import can be retried by a curator.
After a crash, stop all workers and run the offline command below with the same
database environment. Review partial files before retrying.

```bash
poetry run python -m lazybids_ui.maintenance recover-jobs
```

Audit events include actor, project, route template, dataset ID and membership
changes, without individual filenames or tokens. They record the access decision
before file transfer. They do not prove completion. Restrict database access
and arrange independent audit retention before using sensitive studies.

## Migration, backup and rollback

1. Stop writers. Save the original dependency locks, secrets, identity provider
   configuration, managed files and linked storage versions. Back up the entire
   SQLite catalogue using the SQLite backup API, or create a PostgreSQL dump.
2. Restore to a new database and verify catalogue counts and a sample study.
   For the demo the following commands restore into a separate database.

```bash
umask 077
docker compose -f deploy/compose.yaml exec -T db pg_dump -U lazybids -Fc lazybids > catalogue.dump
docker compose -f deploy/compose.yaml exec -T db createdb -U lazybids verify_catalogue
docker compose -f deploy/compose.yaml exec -T db pg_restore -U lazybids --exit-on-error -d verify_catalogue < catalogue.dump
docker compose -f deploy/compose.yaml exec -T db psql -U lazybids verify_catalogue -c 'SELECT count(*) FROM membership'
```

3. Start once to adopt the legacy catalogue. The Alembic upgrade records
   workspace_2, assigns existing entries to project 1, treats their folders as
   linked and creates no shared access grants. Check every path before opening
   the service. Stop the worker and set the intended database URL and issuer
   in the maintenance process environment. Bootstrap the first owner with
   `poetry run python -m lazybids_ui.maintenance bootstrap-owner 1 SUBJECT_ID`.
4. Confirm isolation with two users and compare the selected study manifest.
   Roll back by stopping the service and restoring the previous database, matching
   files and software together. Never point the old unauthenticated service at a
   public listener.

## Research APIs and boundaries

Discover the paged subjects, validation and snapshot routes under /api/v1 in
the generated OpenAPI schema. A curator can capture a labelled manifest. Use
the snapshot ID to retrieve or verify its file digests. A manifest reads every
file, contains sensitive relative paths and records no file contents. Capture
only on stable storage. Removing the catalogue entry removes manifest rows but
preserves physical files. Basic structural checks complement a separate BIDS
validator. File downloads and the viewer both deliver complete image bytes.

The preview assumes a trusted operator, vetted datasets and a single worker.
Indexing, recursive path checks, hashing and ZIP extraction can be expensive.
There is no distributed job queue, automatic recovery, object storage backend,
immutable archive, de-identification pipeline or long-term audit store.

## Keeping a version with its files

[![Watch the versioning preview](media/versions.jpg)](media/versions.mp4)

A curator can record a manifest of relative names, file lengths and SHA-256
digests. It can detect drift. Recovering a previous file requires a preserved
version or a separate backup.

An owner can select **Preserve files** in the workspace or submit
`label=baseline&preserve=true` to `POST /api/v1/datasets/1/snapshots`.
Each capture reads the current source, including hidden files. Stop writers
first. Choose an active parent from this dataset, omit `parent_id` for the
latest active node or set it to zero for a new root. This records lineage.
Selecting a parent does not check it out or modify the source.

![Branching history for synthetic data](media/tree.png)

The service copies each distinct new file into a staging tree, marks it
read-only and reuses matching content via hard links within this source's
preserved history. The working directory stays independent. A new name for
unchanged content costs a directory entry. Changing one byte of a large image
requires storing the entire changed file. Capture hashes all source files and
verifies the staged contents before publication. Empty directories, timestamps
and permissions are outside the manifest. Use a private managed filesystem
supporting hard links and a stable service account. Symbolic links are refused.

Open a preserved dataset directly or use the Python client's version argument.
The verify endpoint compares both the current source and the preserved copy
against the stored manifest. File-level SHA-256 is portable. An IPFS UnixFS
CID would also depend on import settings and the block tree.

### Retiring a version

The owner can enter the version number in **Remove version** or call
`DELETE /api/v1/datasets/1/snapshots/2`. This permanently drops that
manifest and its verified preserved directory, leaving a small lineage record
and an audit event. The API lists active versions, so a deleted parent ID may
be absent. Hard links keep shared bytes alive until the last name disappears.
The working dataset and subsequent versions retain their files. Unexpected
contents or overlapping registered paths block removal. Remove preserved
versions through history before unregistering the source.

### Project storage

![Admin budget and owner view of usage](media/budget.png)

The server admin sets an integer budget in bytes, MiB, GiB or TiB. Blank
means unlimited. Zero prevents growth. Lowering a limit leaves existing data
intact. Owners can see usage and retire versions. Server administration alone
does not grant access to data.

* **Full** counts bytes under each file name.
* **Effective** counts each device and inode once, assigned to the oldest
  remaining managed dataset by ID. The charge moves when that entry disappears.
* **Exclusive** counts bytes whose hard links all belong to this dataset.
  That estimates the content a version removal releases.

For example, a 100 GiB preserved study followed by a revision replacing a
2 GiB file with another 2 GiB file costs 102 GiB in managed file content.
Deleting the first version leaves 100 GiB. External linked sources are shown
separately and do not consume this budget.

Use `GET /api/v1/datasets/1/storage` for size metadata and
`GET /api/v1/projects/1/storage` for project totals. The budget counts managed
imports and preserved files. Unregistered managed imports continue to count
while present on disk. A capped project accepts measurable ZIPs and folder
copies. OpenNeuro downloads and retries of unknown size require an uncapped
project. A project row lock serializes admission. Exceeding capacity gives 507.

### Operational limits

This is file-content accounting. It excludes database rows, temporary uploads,
filesystem overhead, compression and sparse allocation. Keep disk monitoring
and separate backups. Reporting scans metadata and costs time proportional to
file count. Snapshots still read all bytes and long requests may time out.

Back up the database and storage together before the workspace_3 upgrade.
Old captures appear as roots and writable legacy copies remain separate.
Previously unregistered directories cannot be attributed automatically.
Restrict write access to the service. In-place changes to a shared inode
affect every referencing version. Hard links provide no independent backup.

A database transaction and a filesystem rename cannot commit atomically.
After an interruption stop writes and reconcile catalogue paths, UUID
directories and any .removed-UUID directory before cleanup. Restore a renamed
directory if its catalogue entry still exists. Verify against the manifest
before returning to service.

## HTMX and React side by side

[![Watch both clients explore the same synthetic study](media/clients.jpg)](media/clients.mp4)

The 36-second comparison follows the same subject and session through both clients. HTMX shows synchronized images and version verification. The React proof of concept exposes scan metadata, file downloads and the same recorded checksums. The video uses Dutch captions and synthetic data.

## Versions in the HTMX dataset view

Open a dataset and expand **Versions & storage**. Storage is measured when
the panel opens. Researchers can inspect and verify versions. Curators can
capture manifests. Project owners can preserve and remove versions and view
their budget. Server admins who can read the dataset can also adjust the limit
here. Admins without data access use the workspace.

![HTMX version panel for synthetic data](media/htmx-versions.png)

**Manifest** reads the catalogue and shows checksums in pages of 20.
**Verify** reads file contents and compares the source and retained version
with the saved inventory. **Download SHA-256** exports the checksums in
[GNU untagged binary format](https://www.gnu.org/software/coreutils/manual/coreutils.html#cksum-output-modes).
Treat the file as sensitive because it contains relative paths.
From the root of a clean copy, check a trusted export using

```sh
sha256sum --check --strict /path/to/manifest-HASH.sha256
```

This checks listed files. Use **Verify** for added files as well.
Each record contains the lowercase hex SHA-256 digest, a space, an asterisk,
the relative path and LF. Paths use UTF-8, slash separators, bytewise ordering
and GNU escaping for backslashes, newlines and carriage returns. The SHA-256
of this complete export identifies the snapshot contents independently of
dataset name, host, user, label, parent and capture time. Renames change it.
It identifies file paths and bytes and omits empty directories and permissions.

The manifest hash links to
`GET /api/v1/datasets/{ds_id}/manifests/{digest}`. Access still requires
dataset permissions. The same address works while any active version of
this dataset has identical contents. The endpoint returns the checksum file.
Preserved data uses existing hard links and stays on the server.

Back up the catalogue before upgrading to workspace_4. The migration adds
a nullable manifest_sha256 column. New captures store their digest directly.
Older rows remain unchanged. Resolving their hashes may scan older inventories
in the database without reading the underlying image files.
