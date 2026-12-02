# Ops handover: the workspace in a customer VPC

This is what an operator needs to run the creative workspace next to a customer's evo-agents hub: what runs, how to
install and upgrade it, what to watch and what to do when something fails.

## What runs

`deploy/docker-compose.vpc.yml` starts six services:

| Service | Image | What it does |
| --- | --- | --- |
| `postgres` | `postgres:17-alpine` | The workspace's database: brand spaces, campaigns, versions, pins, the brain, the P.O.P library, sign-offs, Curator cycles. Volume `pgdata`. |
| `minio` | `chainguard/minio` | The media bucket (the MinIO server; MinIO's own images are no longer on Docker Hub). Browsers upload and download on presigned URLs, so its port 9000 faces the users' network. Volume `media`. |
| `bucket` | `chainguard/minio` | Creates the bucket once with `mc`, then exits. |
| `migrate` | this repo, target `tools` | Applies the SQL under `drizzle/` to the organization's database (`pnpm migrate`, see Organizations), then seeds the preset named by `PRESET` if one is set, then exits. |
| `render` | this repo, target `render` | The MP4 export of the Video screen: a static ffmpeg 8.0.1 pinned by digest (`mwader/static-ffmpeg:8.0.1@sha256:252705ff88532fa338e7065c21792756552f8fe7c212f84bc503d3c340689594`) behind a queue of `RENDER_CONCURRENCY` jobs (1 or 2). It reads the clips and writes the MP4 straight on the bucket through presigned URLs, then tells the app on `/api/render/callback`, signed with `RENDER_TOKEN`. No published port; limited to `RENDER_CPUS` (default 2), `RENDER_MEMORY` (default 2g) and 256 processes, read-only root, scratch on a tmpfs of `RENDER_SCRATCH` (default 4g). |
| `app` | this repo, target `app` | The Next.js server on port 3000. Starts after `migrate` and `bucket` succeed. |

The app talks to the hub over HTTPS as each signed-in person (app session), and receives the hub's webhooks at
`/api/webhooks/hub`. Customer content stays in the database, the bucket and the `presets/` directory; `src/` holds
none.

## Install

1. Register the app on the hub (a hub admin): `POST /v1/admin/auth-apps` gives the `evk_` secret, and a project
   webhook pointing at `https://<workspace host>/api/webhooks/hub` gives the `evx_` secret. Subscribe the webhook to
   `run.state`, `task.result`, `chat.message` and `curator.proposal`.
2. Create the customer's OpenID Connect client with the redirect URI `https://<workspace host>/api/auth/callback`.
3. Write `deploy/.env` (never commit it). The keys:

   | Key | Value |
   | --- | --- |
   | `HUB_URL` | the hub. The two secrets from step 1 are the organization's: they go into the control plane, sealed under its key, with `pnpm org:add` (see Organizations below) |
   | `WORKSPACE_ROOT_DOMAIN` | the root domain: each organization is served on `<slug>.<root domain>`, the root domain itself only serves the sign-up, the organization-name entry and the platform console. Point the root domain and the wildcard `*.<root domain>` at the app |
   | `CONTROL_DATABASE_URL` | the control plane: the platform's own database, apart from every organization's, holding the directory of organizations |
   | `PROVISION_DATABASE_URL` | the Postgres role that `pnpm org:provision` alone uses, with CREATEDB and CREATEROLE and no superuser: it makes each organization's role and database. The app never connects with it |
   | `PLATFORM_MASTER_KEY` | the platform's master key: `openssl rand -base64 32`. It wraps each organization's data key, under which the organization's secrets are sealed in the control plane: its database password, its bucket key, its hub app and webhook secrets and its connectors' provider keys. Keep it in a secret manager, never with the database backups or in the same place: a backup together with its key gives away every secret. A connector with no stored key runs in sandbox mode; one whose key does not open is not: its calls fail with "the key does not open" and go to the route's fallback, and its long jobs fail. An upgrade from `CONNECTOR_MASTER_KEY` sets this to the same value (the old name is still read when this one is unset) |
   | `PLATFORM_MASTER_KEY_PREVIOUS` | only during a rotation: the old master key, until `pnpm org:rekey` has wrapped every organization's key again |
   | `ORG_POOL_MAX` | optional: connections each organization's database pool may hold (default 3, at most 20). A pool idle for 5 minutes is closed, so many organizations share one Postgres's connection ceiling |
   | `EVO_HUB_TOKEN` | the workspace's ops identity: a token of an admin of the enterprise's hub projects. Only it creates a brand space's graph audience chat and takes people out of it, so without it a person removed from a space keeps reading the space's graph until `pnpm kg:sync` runs with it |
   | `SESSION_KEY` | a long random string: `openssl rand -base64 48` |
   | `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI` | from step 2 |
   | `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | required, new random values: `openssl rand -hex 24` (the database password goes into a URL, so keep it to letters and digits). Without them `postgres` and `minio` refuse to start; MinIO wants 8 characters or more |
   | `MINIO_ROOT_USER` | the bucket's root user (default `workspace`) |
   | `S3_PUBLIC_ENDPOINT` | the address of MinIO's port 9000 that both browsers and the app container reach, for example `https://media.lumenops.example` behind the customer's load balancer |
   | `MINIO_BIND`, `APP_BIND`, `APP_PORT` | the interfaces the two published ports listen on (default `127.0.0.1`) |
   | `PRESET` | the preset directory under `presets/` to seed, for a first install |

   A provider key can also be sealed from a secret store without a browser: `pnpm connector:key <connector> --by <login> [--org <slug>] < key`
   (stdin is the key, or a JSON object of the fields for a connector that takes several). It never prints the key; the
   approvals and the brand-space switch stay on the Connectors screen.
   | `CONNECTOR_WEBHOOK_BASE` | optional: the https origin providers call back on when a long job ends; a callback only makes the worker poll the job now, the result is always read from the provider with the key. Without it the worker polls on its own schedule |
   | `CONNECTOR_WORKER` | `off` on a replica that should not run the long-job worker |
   | `RENDER_TOKEN` | required for MP4 export, a new random value of 16 characters or more (`openssl rand -hex 24`). The app and the render service both read it; without it `render` refuses to start and the Video screen's Export button stays off |
   | `RENDER_CONCURRENCY`, `RENDER_MAX_QUEUED`, `RENDER_TIMEOUT_MS` | optional: exports cut at once (1 or 2, default 1), exports that may wait (default 4; past it Export answers "queue full"), and the longest an export may run (default 900000 ms) |
   | `RENDER_MEDIA_HOSTS` | optional: the hosts the render service may read media from and write to, comma-separated (default `minio:9000`). Add the hosts of live video and voice connectors whose clips are played from their own addresses |

4. Check the file and start:

   ```bash
   docker compose -f deploy/docker-compose.vpc.yml config -q
   docker compose -f deploy/docker-compose.vpc.yml up -d --build
   docker compose -f deploy/docker-compose.vpc.yml logs migrate
   ```

5. Map each brand space to its hub project (`spaces.hub_project`) and add the members with their roles
   (`space_members`). A space with no hub project sends nothing to the hub: no DLP inspection, so no dispatch; its
   Curator replays run in the local sandbox and its brain does not sync.
   A Curator approval writes its lines into the crew's agent instructions on the hub as the Creative Director, and
   the hub lets only an admin of the project edit an agent: make the Creative Directors admins of the brand's hub
   project, or the approval applies the brain and the templates and names the agents an admin still has to update.

## Organizations

The app serves many organizations from one deployment. Each has its own database and its own bucket; the control
plane (`CONTROL_DATABASE_URL`, its migrations under `drizzle-control/`) holds only their directory: slug, name,
status, bucket, hub app and hub project, and their secrets sealed under each organization's own data key (its
database URL with its role's password, its bucket key, its hub app and webhook secrets). No business data is there.
Each organization's database is owned by a role of its own, which no other database lets in (PUBLIC has no
CONNECT, the control plane's included, once `pnpm migrate --control` has run); its bucket is reached with an access
key whose policy names that bucket alone, and its media is presigned with that key. A request's organization comes from its host alone:
`<slug>.<root domain>`. An unknown slug, an organization still verifying its email (`pending_verification`) and a
suspended one get a 404 read from the control plane, without reaching any organization's database; one waiting for
the platform's approval (`pending_approval`) and an active one are served. The session cookie belongs to the host
(no `Domain`), and a session made on one organization's host is refused on another's; every write to the app's API
must come from a page of the organization's own subdomain (its `Origin`). Nothing falls back to a default
database: code that reaches the database outside an organization fails.

The long-job worker, the crew driver and the drive imports go over the served organizations in turn, each in its own
database. The health check (`/api/health`) and the render service's callback answer on the app's internal address
too; the render job's id carries its organization.

Make a new organization: its data key, its database and role, the migrations, its bucket and access key (with
MinIO, through its admin API with the platform's S3 keys). A run that failed part way is run again as it was: the
steps done are kept, the rest finished, nothing made twice.

```bash
CONTROL_DATABASE_URL=... pnpm migrate --control          # once, and at each upgrade
CONTROL_DATABASE_URL=... PROVISION_DATABASE_URL=... PLATFORM_MASTER_KEY=... S3_ENDPOINT=... S3_ACCESS_KEY_ID=... S3_SECRET_ACCESS_KEY=... \
  pnpm org:provision acme --name "Acme" [--status active]
```

Add or update an organization, pointing it at a database that already exists (`ORG_HUB_APP_SECRET` and
`ORG_WEBHOOK_SECRET`, when set, are its hub secrets):

```bash
CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... ORG_DATABASE_URL=... [ORG_HUB_APP_SECRET=...] [ORG_WEBHOOK_SECRET=...] pnpm org:add acme --name "Acme" --bucket acme-media --hub-app cw-acme [--hub-project acme] [--status active]
CONTROL_DATABASE_URL=... pnpm migrate --org acme
```

The secrets are read from the environment, sealed under the organization's key and never printed. After a rotation of
the master key (the new one in `PLATFORM_MASTER_KEY`, the old one in `PLATFORM_MASTER_KEY_PREVIOUS`), `pnpm org:rekey`
wraps every organization's key again; the secrets sealed under those keys do not change. The scripts that work on an organization's data
(`pnpm migrate`, `pnpm seed`, `pnpm crew:sync`, `pnpm kg:sync`, `pnpm connector:key`) take `--org <slug>` for one
organization or `--all-orgs` for every served one; without either they work on the only organization there is, and
refuse when there are several. For local work, `WORKSPACE_ROOT_DOMAIN=localhost` serves `http://acme.localhost:3000`.

## Upgrade

```bash
git pull
docker compose -f deploy/docker-compose.vpc.yml up -d --build
```

`migrate` runs again before the new `app` starts; a migration is applied once. Back the database up first
(below). Leave `PRESET` empty after the first install unless the preset itself changed: the seed upserts the preset's
rows and does not remove what the teams added.

### From a stack that ran with the default passwords

Stacks installed before the passwords became required run with the database password `workspace`, a MinIO image
that ran as root, and the MinIO password `workspace-secret`. The volumes keep the first two, so do this once, in
order, after `git pull` and before `up`:

1. Back the database up (below), then set new `POSTGRES_PASSWORD` and `MINIO_ROOT_PASSWORD` in `deploy/.env`.
   PostgreSQL reads `POSTGRES_PASSWORD` only when it creates the volume, so the database still answers to
   `workspace` until you change it. Start it alone and set the new one (the container reads it from its own
   environment, so it is not typed on the command line):

   ```bash
   docker compose -f deploy/docker-compose.vpc.yml up -d postgres
   docker compose -f deploy/docker-compose.vpc.yml exec postgres sh -c \
     'echo "ALTER USER workspace PASSWORD :'"'"'pw'"'"'" | psql -U workspace -d workspace -v pw="$POSTGRES_PASSWORD"'
   ```

   To keep the old password instead, set `POSTGRES_PASSWORD=workspace`; the stack then starts, but anyone who knows
   the default can log in.
2. The new MinIO image runs as uid 65532 and cannot write files the old one wrote as root (`minio` stops with "file
   access denied ... write permissions for the backend"). Hand the volume to that user:

   ```bash
   docker compose -f deploy/docker-compose.vpc.yml run --rm --no-deps --user 0 --entrypoint sh minio \
     -c 'chown -R 65532:65532 /data'
   ```

   MinIO takes the new `MINIO_ROOT_PASSWORD` on the next start; the bucket and its objects stay.
3. `docker compose -f deploy/docker-compose.vpc.yml up -d --build`.

## Health

- `GET /api/health?live`: the process answers. The container's health check uses it.
- `GET /api/health`: readiness, `{"ok", "configuration", "database", "hub", "media bucket", "render"}` as booleans;
  503 when the database is down. `render` is false when the render service does not answer its `/health` or no
  `RENDER_TOKEN` is set. `configuration` false means a required setting is missing from `deploy/.env`; every other
  probe then reports down. On an organization's host, `database` and `media bucket` are that organization's; on the
  root domain and the internal address, `database` is the control plane and there is no `media bucket`. The
  executive dashboard shows the same probes as SLA readiness, with their latency.

## Backups

- Database: `docker compose -f deploy/docker-compose.vpc.yml exec postgres pg_dump -U workspace -Fc workspace > workspace-$(date +%F).dump`,
  restore with `pg_restore -U workspace -d workspace --clean`.
- Media: mirror the bucket, `mc mirror local/workspace-media <backup target>`.

Keep at least one daily copy of each for 30 days.

## When something fails

| Symptom | Cause and action |
| --- | --- |
| `app` does not start, `migrate` exited non-zero | Read `logs migrate`; fix the database or the migration, then `up -d` again. |
| Sign-in loops back to the start page | `OIDC_*` or `SESSION_KEY` wrong, or the redirect URI differs from the one registered. |
| "the hub refused" on a send or a sync | The person lacks a role on the hub project, or the organization's hub app secret was revoked (set it again with `pnpm org:add`). |
| Brain sync answers "unavailable" naming `PUT /v1/x/docs/{project}/documents/{slug}` | The hub refuses app-session writes on this core-plugin route (its Origin check), or the docs feature is off for the project. The brain stays in the workspace; sync works again once the hub accepts it. |
| A Curator replay stays "waiting for its report" | The hub task run has not ended, or its agent wrote no `{"arm_a", "arm_b", "total"}` line. Look up the task in the hub; reject the cycle and start again if it failed. |
| Dashboard shows "The hub did not give the counts" | `GET /v1/projects/{p}/dlp-policy` refused the person: give them reader access to the project. |
| Export MP4 fails with "the render service lost the job" | `render` restarted while the job ran (its queue lives in memory). Export again. |
| Export MP4 fails with "the MP4 is not in the bucket" or "the bucket refused the upload" | The presigned PUT did not reach MinIO: check that `render` reaches `minio:9000` and that `RENDER_MEDIA_HOSTS` names it. |
| Export MP4 fails with "ffmpeg stopped" | Over `RENDER_TIMEOUT_MS` or out of memory: raise `RENDER_MEMORY` or `RENDER_TIMEOUT_MS`, or keep `RENDER_CONCURRENCY` at 1. |
| Uploads fail in the browser | `S3_PUBLIC_ENDPOINT` is not reachable from the browser, or the bucket's CORS does not allow the workspace origin. |

## Hub routes the app calls

`contracts/hub-seam.json` lists them; the seam `creative-hub-v1` in the harness checks that the hub's OpenAPI keeps
each one.
