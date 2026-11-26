# Ops handover: the workspace in a customer VPC

This is what an operator needs to run the creative workspace next to a customer's evo-agents hub: what runs, how to
install and upgrade it, what to watch and what to do when something fails.

## What runs

`deploy/docker-compose.vpc.yml` starts five services:

| Service | Image | What it does |
| --- | --- | --- |
| `postgres` | `postgres:17-alpine` | The workspace's database: brand spaces, campaigns, versions, pins, the brain, the P.O.P library, sign-offs, Curator cycles. Volume `pgdata`. |
| `minio` | `chainguard/minio` | The media bucket (the MinIO server; MinIO's own images are no longer on Docker Hub). Browsers upload and download on presigned URLs, so its port 9000 faces the users' network. Volume `media`. |
| `bucket` | `chainguard/minio` | Creates the bucket once with `mc`, then exits. |
| `migrate` | this repo, target `tools` | Applies the SQL under `drizzle/` (`pnpm migrate`), then seeds the preset named by `PRESET` if one is set, then exits. |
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
   | `HUB_URL`, `HUB_APP_NAME`, `HUB_APP_SECRET`, `HUB_WEBHOOK_SECRET` | the hub and the two secrets from step 1 |
   | `SESSION_KEY` | a long random string: `openssl rand -base64 48` |
   | `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI` | from step 2 |
   | `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | required, new random values: `openssl rand -hex 24` (the database password goes into a URL, so keep it to letters and digits). Without them `postgres` and `minio` refuse to start; MinIO wants 8 characters or more |
   | `MINIO_ROOT_USER` | the bucket's root user (default `workspace`) |
   | `S3_PUBLIC_ENDPOINT` | the address of MinIO's port 9000 that both browsers and the app container reach, for example `https://media.lumenops.example` behind the customer's load balancer |
   | `MINIO_BIND`, `APP_BIND`, `APP_PORT` | the interfaces the two published ports listen on (default `127.0.0.1`) |
   | `PRESET` | the preset directory under `presets/` to seed, for a first install |
   | `CONNECTOR_MASTER_KEY` | the master key that seals the connectors' provider keys: `openssl rand -base64 32`. Keep it in a secret manager, never with the database backups or in the same place: a backup together with its key gives away every provider key. Without it no key can be added. A connector with no stored key runs in sandbox mode; a connector whose key was sealed under a master key that is not set (or not this one) is not run in sandbox mode: its calls fail with "the key does not open" and go to the route's fallback, and its long jobs fail |
   | `CONNECTOR_MASTER_KEY_PREVIOUS` | only during a rotation: the old master key, until every key is sealed again (rotate each key on the Connectors screen) |
   | `CONNECTOR_WEBHOOK_BASE` | optional: the https origin providers call back on when a long job ends; a callback only makes the worker poll the job now, the result is always read from the provider with the key. Without it the worker polls on its own schedule |
   | `CONNECTOR_WORKER` | `off` on a replica that should not run the long-job worker |

4. Check the file and start:

   ```bash
   docker compose -f deploy/docker-compose.vpc.yml config -q
   docker compose -f deploy/docker-compose.vpc.yml up -d --build
   docker compose -f deploy/docker-compose.vpc.yml logs migrate
   ```

5. Map each brand space to its hub project (`spaces.hub_project`) and add the members with their roles
   (`space_members`). A space with no hub project sends nothing to the hub: no DLP inspection, so no dispatch; its
   Curator replays run in the local sandbox and its brain does not sync.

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
- `GET /api/health`: readiness, `{"ok", "configuration", "database", "hub", "media bucket"}` as booleans; 503 when
  the database is down. `configuration` false means a required setting is missing from `deploy/.env`; every other
  probe then reports down. The executive dashboard shows the same probes as SLA readiness, with their latency.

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
| "the hub refused" on a send or a sync | The person lacks a role on the hub project, or `HUB_APP_SECRET` was revoked. |
| Brain sync answers "unavailable" naming `PUT /v1/x/docs/{project}/documents/{slug}` | The hub refuses app-session writes on this core-plugin route (its Origin check), or the docs feature is off for the project. The brain stays in the workspace; sync works again once the hub accepts it. |
| A Curator replay stays "waiting for its report" | The hub task run has not ended, or its agent wrote no `{"arm_a", "arm_b", "total"}` line. Look up the task in the hub; reject the cycle and start again if it failed. |
| Dashboard shows "The hub did not give the counts" | `GET /v1/projects/{p}/dlp-policy` refused the person: give them reader access to the project. |
| Uploads fail in the browser | `S3_PUBLIC_ENDPOINT` is not reachable from the browser, or the bucket's CORS does not allow the workspace origin. |

## Hub routes the app calls

`contracts/hub-seam.json` lists them; the seam `creative-hub-v1` in the harness checks that the hub's OpenAPI keeps
each one.
