# Dazah Project

This workspace contains the Dazah platform parts used together during local
development:

- `dazah-backend/` - FastAPI modular monolith and business API.
- `dazah-frontend/` - Next.js App Router frontend.
- `dazah-agent-runtime/` - Dazah Agent workflows and recovery.

See [business ownership](docs/business-module-boundaries.md) and
[repository checks](.github/workflows/ci.yml).

## Daily Development

Start the complete root development stack (backend, frontend, Agent worker,
PostgreSQL, Redis, and MinIO):

```powershell
Copy-Item .env.local.example .env.local
.\scripts\dev.ps1
```

Reuse the existing development images without rebuilding:

```powershell
.\scripts\dev.ps1 -NoBuild
```

Startup only checks database revisions; it never applies migrations. If a
migration is pending, review the target database and revisions, then run:

```powershell
.\scripts\dev.ps1 -Migrate -NoBuild
```

Type the displayed confirmation to authorize that invocation. For an already
authorized non-interactive run, pass the exact reviewed phrase with
`-MigrationApproval`. Approval is piped to a disposable `run --rm` container;
it must not be saved in environment files or container commands. The migration
service has a separate profile and defaults to a read-only check. The launcher
removes stopped migration containers left by older configurations, without
removing database volumes. After migration, start the stack normally.

The development frontend mounts `src`, `public`, `next.config.ts`,
`postcss.config.mjs` and `tsconfig.json` read-only. Inside the container,
`scripts/dev-frontend.mjs` reconciles `/workspace/src` with the private Linux
copy at `/app/src` before startup and after edits. Turbopack uses native file
events there. Watchpack polls mounted configuration files. You can close the
terminal after startup. The legacy `-NoWatch` switch is accepted for compatibility.
Edit the host files only. Changes made in the container copy are disposable.
Dependencies stay in the image and the compiler cache uses a Docker volume.
Rebuild after package or lockfile changes.

When upgrading from Compose Watch, stop the old watch session with Ctrl+C
and recreate just the development frontend once from the repository root.

```powershell
docker compose --env-file .env.local -f compose.dev.yml up -d --no-deps --no-build --force-recreate frontend
```

The development API, Agent worker and optional quality mirror worker monitor
Python and JSON files in `dazah-backend/app` and `dazah-agent-runtime/src`.
Keep `WATCHFILES_FORCE_POLLING=true` for Windows mounts. The Linux development
API and workers poll mounted sources in batches using metadata-only handles.
The API spreads idle scans across the polling interval. It yields to the
worker's source reads for up to 250 ms at a time during an update.
During bursts the API checks recently edited files and their parent directories
while a background scan rotates through the entire tree. It rechecks background
differences before applying them and checks neighboring files when grouping
saves. A full check still
precedes a fallback to process replacement.
It checks directories in the background and reopens replaced files after
atomic saves. If handles are unavailable it falls back to path scans.
No host watcher is required.
The API groups adjacent saves and validates all affected business functions and
methods before updating them together. It supports multiple loaded modules
and multiple bodies per file. A syntax error holds the batch until the next
save. If files change during validation, the API retries with the latest
contents. Before falling back to a fresh process, the poller checks for
additional changes to include in the batch. Already running calls keep
their current frame.

For structural edits in loaded business modules the API can stage new imports,
function signatures, Pydantic models and leaf HTTP routers. It follows direct
Python imports, refreshes their consumers and replays the affected router
mounts with the original prefixes and dependencies. Import candidates and
parsed syntax trees are cached by source bytes. Staged bytecode also keys on
the filename, preserved declarations and imports rebound to this batch.
Every update executes it with fresh bindings. Repeated mounts of the same
response type share serialization analysis only within one update. Once all
module declarations have run, repeated mounts reuse dependency analysis for
matching callables, path parameter names, scopes and cache settings. Each mount
receives its own dependency graph and fields, including its prefix and guards.
The templates are discarded before publication. A successful batch logs
`Development module update applied` and invalidates the cached OpenAPI document.
This path does not reinitialize the application lifespan. Dynamic imports,
existing instances and arbitrary references stored in application state cannot
always be tracked. Use a fresh process when changing such state.

Untracked files, ORM mappings, cyclic imports, router composition and unsupported
registration code fall back to a full process handover. A newer save cancels
an obsolete import before startup. The API
reads mounted Python sources in parallel and reuses compiled code only when
the source digest matches in the supervisor's private temporary directory.
Each replacement rebuilds its models and dependency graphs. The development API
freezes the initial import graph once before lifespan startup. Initial cycles
can remain until worker exit. Later updates and requests use normal garbage
collection. FastAPI signature
and parameter caches last only for that import. Alembic scans run alongside
the import and are rechecked against the mounted files before the database
version check completes. For incremental updates compare `Development detected`
(scan and batch timing), `Development round trip` (socket request to reply)
and `Development API processing` (worker time within that round trip).
For process replacements look for `Development API import took` and
`Application startup complete` in the app logs to distinguish import time
from startup and scheduler drain time.

Background workers finish running jobs before restarting. A single change
restarts the worker immediately after draining. If another save interrupts a
restart within ten seconds, the next launch waits for three seconds without
a change, capped at ten seconds. This does not delay API publication.
Dependencies, container settings,
the reload supervisor itself and schema migrations still need their normal
development update steps.

For faster source reloads on Windows, use the hybrid native-development
launcher. It keeps PostgreSQL, Redis, and MinIO in Docker, while running
the Backend, Frontend, and Agent worker as local processes:

```powershell
.\scripts\dev-native.ps1
```

On the first run, or after dependency changes, synchronize native dependencies:

```powershell
.\scripts\dev-native.ps1 -Sync
```

The launcher uses `pnpm` when it is available and otherwise falls back to
Node.js Corepack, using the `pnpm@10.33.0` version declared by the project.
The launcher checks the database revision before starting the Backend,
and directs pending migrations to the explicitly confirmed Docker command above.
It automatically maps Compose service URLs to localhost, and uses Next.js
Turbopack by default. Use `-FrontendWebpack` if the Webpack development
command is needed. Before starting Frontend, it stops a leftover Next.js
process for this project while preserving `.next/dev` so compiled routes can be
reused across restarts. Use `-ResetFrontendCache` only to recover from a stale
development route graph. The launcher also probes a protected page route before
reporting Frontend as ready. Press `Ctrl+C` to stop the three native processes;
the infrastructure containers remain running. Stop those containers explicitly
when the development environment is no longer needed:

```powershell
docker compose --env-file .env.local -f compose.dev.yml stop db redis minio
```

Useful local URLs:

- Frontend: http://localhost:3000
- Backend API docs: http://localhost:8000/docs
- Agent worker health: `docker compose --env-file .env.local -f compose.dev.yml ps agent-worker`
- MinIO console: http://localhost:9001

## API Type Sync

After backend API changes, install the backend and frontend development
dependencies and regenerate the contract from the root:

```powershell
.\scripts\generate-api.ps1
```

This runs:

1. `uv run --no-sync python scripts/export_openapi.py` writes `dazah-backend/openapi.json`.
2. `node scripts/generate-api.mjs` uses that OpenAPI file to write the frontend
   snapshot and TypeScript types in `dazah-frontend/src/types/generated/`.

Commit the backend `openapi.json` and frontend generated schema together when
the API contract changed.

## Configuration Notes

- Environment configuration has one source per environment: the workspace
  root `.env.local` for development and the workspace root `.env` for
  production. Do not create `.env`, `.env.local`, or other environment files
  inside `dazah-backend/`, `dazah-frontend/`, or `dazah-agent-runtime/`.
- The root `.env.local` is used by native development and `compose.dev.yml`;
  the production host keeps its root `.env` at `/opt/dazah/current/.env`.
- Browser-side frontend code must call relative `/api/v1/...` paths.
- Frontend server-side code must use `API_BASE_URL`.
- Do not use `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_API_URL`, or similar
  variables for backend API access.
- Do not introduce a global Feishu configuration store; each business module
  owns its own Feishu configuration source.

## Root Docker Images

The root Dockerfiles expose one target per application service while preserving
the platform's separate-container architecture:

| Environment | Dockerfile | Runtime environment file |
| --- | --- | --- |
| Production | `Dockerfile` | `.env` |
| Development | `Dockerfile.dev` | `.env.local` |

Available targets are `backend` and `frontend`. The Agent worker uses the backend image.

Start the complete development stack from the workspace root:

```powershell
Copy-Item .env.local.example .env.local
docker compose --env-file .env.local -f compose.dev.yml up -d --build
```

The development frontend reconciles its named `node_modules` volume with
`pnpm-lock.yaml` on every start, so dependency changes do not require manual
volume removal.

Environment files are runtime inputs and are intentionally excluded from the
Docker build context. Never copy production credentials into an image. Use
`.env.example` and `.env.local.example` as templates.

Production uses the root `compose.yml` and a single root `.env`. The application
images and dependency images must be built or pulled on a connected workstation,
exported with `docker save`, uploaded, and loaded on the Linux host before:

```bash
docker compose --env-file .env -f compose.yml config --quiet
docker compose --env-file .env -f compose.yml up -d
```

Production services use `pull_policy: never`, so deployment does not depend on
the server reaching an image registry. The root Compose runs Alembic migrations
to `head` before starting the backend. Dockerfiles, `.dockerignore` files and
Compose files in the frontend and backend directories have been
removed; all container builds and orchestration must use these root files.

See the [Agent runtime cutover guide](docs/dazah-agent-runtime-cutover.md) for the isolated procurement pilot and the first deployment.
