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

The default capture is a manifest. Project owners can tick **Keep a full copy
in managed storage** in the Workspace or send a form with `preserve=true` and
`label=baseline` to `POST /api/v1/datasets/1/snapshots`. This copies the entire
study tree, including hidden files. Review its contents before capture. The
storage location must be outside the study. Use a dedicated managed root with
enough space for a full copy. The operation reads the source to create a
manifest, copies the files and hashes the result before registration. Quiesce
writers first. Long requests may need a higher proxy timeout.

A successful copy is a separate dataset under the same project permissions.
Select it directly in the browser or use the Python client's version argument.
The verification response compares the source (`matches`) and, if retained,
the copy (`preserved_matches`) with the original manifest. Restrict changes
to managed storage. This is a verified copy, without filesystem immutability.
An interrupted database commit after the file move may leave an unregistered
folder. Reconcile managed directories against the catalogue before cleanup.

Unregistering a copy clears the version link but preserves its physical files.
Unregister copies before removing their source. A workspace_1 database receives
a nullable link column on upgrade to workspace_2. Existing captures remain
manifest-only. As with the first migration, save a full backup before upgrading.
