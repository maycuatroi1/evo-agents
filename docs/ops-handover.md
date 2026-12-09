# Ops handover: the creative workspace, SaaS and private installation

This is what an operator needs to run the creative workspace next to an evo-agents hub: the two ways it runs, what
runs, how to install and upgrade it, what to watch and what to do when something fails.

## Two modes

The same images run in two modes. Both have a control plane (`CONTROL_DATABASE_URL`, the directory of organizations)
and give each organization its own database, bucket, hub app, data key and sign-in; they differ in who makes the
organizations and how a request finds its organization.

| | SaaS | Private installation (customer VPC) |
| --- | --- | --- |
| Organizations | many: people sign up at `https://<root domain>/signup`, verify their address, and a platform admin approves them in the console (`/platform`) | one, made by `pnpm org:import` |
| Where an organization is served | `https://<slug>.<root domain>` | `https://<root domain>` itself (`WORKSPACE_SINGLE_ORG=<slug>`); no other host answers |
| Sign-up and platform console | on the root domain | none: `/start`, `/signup`, `/platform` and `/api/platform/*` answer 404 |
| Hub app and project | made by the approval with `HUB_ADMIN_TOKEN` (`cw-<slug>`), added to the SaaS worker | the customer's own (`creative-workspace` for an installation from before), its secrets given to `pnpm org:import` |
| DNS and certificates | the root domain and the wildcard `*.<root domain>`, a wildcard certificate by DNS-01 | one name and its certificate |
| Compose file | the app and `tools` images behind the platform's proxy | `deploy/docker-compose.vpc.yml` |

`WORKSPACE_SINGLE_ORG` is the one switch: set to a slug, the app serves that organization on the root domain and turns
off self sign-up and the platform console; empty, it is the SaaS.

Sign-in is each organization's own, in both modes: email and password (invitations, with TOTP the admin can require),
and the OIDC or SAML 2.0 connection an admin sets on the Access screen. The redirect URI an OIDC provider must allow is
`https://<organization host>/api/auth/sso/callback/oidc`, shown on that screen. The app reads no `OIDC_*` of its own:
those variables are only the input of `pnpm org:import`.

## Platform secrets

These belong to the platform, not to an organization, and live in the environment (a secret manager, never a commit).
An organization's own secrets (its database password, bucket key, hub app and webhook secrets, SSO client secret,
connector keys) are sealed in the control plane or its database under its data key.

| Key | What it is | Mode |
| --- | --- | --- |
| `PLATFORM_MASTER_KEY` | 32 bytes (`openssl rand -base64 32`). It wraps each organization's data key. Keep it apart from the database backups: a backup together with its key gives away every secret. Rotation: the old value to `PLATFORM_MASTER_KEY_PREVIOUS`, a new one here, then `pnpm org:rekey` | both |
| `SESSION_KEY` | a long random string (`openssl rand -base64 48`): with each organization's key it derives that organization's sign-in secret, and it seals the hub sessions kept server-side | both |
| `CONTROL_DATABASE_URL` | the control plane's database | both |
| `PROVISION_DATABASE_URL` | the Postgres role that makes databases and roles (CREATEDB and CREATEROLE; in the private installation the stack's superuser). `pnpm org:provision` and `pnpm org:import` alone use it; the app never connects with it | both |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | the platform's S3 keys: they reach every organization's bucket, and with MinIO make each new organization's bucket and its own access key | both |
| `MAILGUN_API_KEY`, `MAILGUN_DOMAIN` | the sign-in mail (below) | both |
| `HUB_ADMIN_TOKEN` | a hub admin's token: the console's approval makes an organization's hub app, project, DLP policy, webhook and grants with it, and a suspension revokes the app. Read by those root-domain routes alone | SaaS |
| `SAAS_WORKER_ID` | the hub worker every approved organization's project is added to (below) | SaaS |
| `EVO_HUB_TOKEN` | the workspace's ops identity on the hub: it creates a brand space's graph audience chat and takes people out of it | both |
| `RENDER_TOKEN` | shared by the app and the render service, 16 characters or more | both |

Platform admins are made only by `pnpm platform:admin <email>` (a password and a TOTP secret, sealed under the master
key); there is no other way in to the console.

## SaaS

### DNS

Point the root domain and the wildcard `*.<root domain>` at the platform's proxy (an `A`/`AAAA` record each, or a
`CNAME` to the proxy's name). Every organization is a subdomain, so nothing changes in DNS when one signs up. The slugs
the platform keeps for itself (`RESERVED_SLUGS` in `src/lib/platform/signup.ts`) are refused at
sign-up.

### Certificates

A wildcard certificate can only be issued through the DNS-01 challenge: the CA checks a TXT record under
`_acme-challenge.<root domain>`, which HTTP-01 cannot answer for `*`. Give the proxy an API token of the DNS provider
that may edit that zone's TXT records alone, and one certificate for `<root domain>` and `*.<root domain>`. With
Traefik (Dokploy), a certificate resolver with `dnsChallenge` (for example `provider: cloudflare` and
`CF_DNS_API_TOKEN`) and a router whose `tls.domains` names `main: <root domain>` and `sans: *.<root domain>`. Renewal
is the proxy's; watch its log for a failed challenge before the 30 days before expiry run out.

### Mailgun

Sign-up verification, invitations, password resets and address verification go through Mailgun's API:
`MAILGUN_API_KEY` (a sending key of the domain), `MAILGUN_DOMAIN` (the verified sending domain, with its SPF and DKIM
records published), `MAILGUN_API_URL` (`https://api.eu.mailgun.net` for an EU domain) and, if wanted, `MAIL_FROM`
(default `<organization> <no-reply@<domain>>`). The mail is in Vietnamese and English. Outside production with no key it
is written to the server log; in production without a key, sign-up and invitations fail.

### The SaaS worker

An organization's crew and task runs execute on an evo-agents worker of the hub. The platform runs one worker for
every SaaS organization: start it on a machine of the platform (`evo-agents worker`), owned by the member whose token is
`HUB_ADMIN_TOKEN` (only a worker's owner may change its projects), and put its id in `SAAS_WORKER_ID`. The approval
adds the organization's project to it; a suspended organization's hub app is revoked, so its runs stop. Watch its
capacity as organizations are approved: a project waits in the worker's queue when it is busy.

### Run it

The app image with the platform secrets above, `WORKSPACE_ROOT_DOMAIN` and no `WORKSPACE_SINGLE_ORG`; the `tools`
image (`pnpm migrate --control && pnpm migrate --all-orgs`) before each new app version; then:

```bash
CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... pnpm platform:admin ops@example.org
```

A sign-up holds its slug while its link is valid, is provisioned when its address is verified, and waits for approval
(the workspace works without AI until then). Approval in the console runs the hub steps; each is recorded, so a failed
approval is approved again and finishes the rest.

### The platform's model keys

An organization's connector without a key of its own calls with the platform's key of its provider: Google (Gemini
image, Imagen, Veo, Gemini TTS, Lyria), OpenAI (gpt-image), ElevenLabs and Kling. Each is sealed under the master key
in the control plane and never leaves the server. Store each with the value of its hub secret on standard input (the
hub never shows a secret, so it comes from where the secret's value is kept), never on the command line:

```bash
CONTROL_DATABASE_URL=... PLATFORM_MASTER_KEY=... pnpm platform:key google --by ops@example.org < gemini-api-key.txt
```

`google` takes the value of `gemini-api-key`, `openai` that of `openai-api-key`, `elevenlabs` that of `elevenlabs-api-key`, `kling` that of `kling-api-key`
(`accessKey:secretKey`). Kling turns on as soon as its key is stored. The console turns the platform's keys on or off for
each organization and sets the monthly cap of its calls with them (50 USD unless changed); a call that would pass it is
refused. Those calls are in the organization's call log with the source `platform`.

The language models run through the hub provider accounts `openai-creative` and `gemini-creative`
(`presets/saas/provider-accounts.json`), owned by the `HUB_ADMIN_TOKEN` member, whose `openai-api-key` and
`gemini-api-key` secrets they draw from. Approval binds each organization's project to them. For the organizations
approved before, run once `pnpm platform:sync`, which also puts the DLP policy again with its newer kinds.

## Private installation

### What runs

`deploy/docker-compose.vpc.yml` starts six services:

| Service | Image | What it does |
| --- | --- | --- |
| `postgres` | `postgres:17-alpine` | Two databases: `workspace`, the organization's (brand spaces, campaigns, versions, pins, the brain, the P.O.P library, sign-offs, Curator cycles, members and sign-in), and `control`, the control plane's directory of its one organization. Volume `pgdata`. |
| `minio` | `chainguard/minio` | The media bucket (the MinIO server; MinIO's own images are no longer on Docker Hub). Browsers upload and download on presigned URLs, so its port 9000 faces the users' network. Volume `media`. |
| `bucket` | `chainguard/minio` | Creates the bucket once with `mc`, then exits. |
| `migrate` | this repo, target `tools` | `pnpm org:import`: makes and migrates the control plane, migrates the organization's database and puts the organization in the directory (see From a deployment of one organization), then seeds the preset named by `PRESET` if one is set, then exits. It alone reads the organization's hub secrets and `OIDC_*`. |
| `render` | this repo, target `render` | The MP4 export of the Video screen: a static ffmpeg 8.0.1 pinned by digest (`mwader/static-ffmpeg:8.0.1@sha256:252705ff88532fa338e7065c21792756552f8fe7c212f84bc503d3c340689594`) behind a queue of `RENDER_CONCURRENCY` jobs (1 or 2). It reads the clips and writes the MP4 straight on the bucket through presigned URLs, then tells the app on `/api/render/callback`, signed with `RENDER_TOKEN`. No published port; limited to `RENDER_CPUS` (default 2), `RENDER_MEMORY` (default 2g) and 256 processes, read-only root, scratch on a tmpfs of `RENDER_SCRATCH` (default 4g). |
| `app` | this repo, target `app` | The Next.js server on port 3000. Starts after `migrate` and `bucket` succeed. |

The app talks to the hub over HTTPS as each signed-in person (app session), and receives the hub's webhooks at
`/api/webhooks/hub`. Customer content stays in the database, the bucket and the `presets/` directory; `src/` holds
none.

### Install

1. Register the app on the hub (a hub admin): `POST /v1/admin/auth-apps` gives the `evk_` secret, and a project
   webhook pointing at `https://<workspace host>/api/webhooks/hub` gives the `evx_` secret. Subscribe the webhook to
   `run.state`, `task.result`, `chat.message` and `curator.proposal`. An installation from before keeps its app
   `creative-workspace` and its secrets: do not make a new one, or every hub login and grant is lost.
2. The customer's OpenID Connect client, if it signs in through one: its redirect URI is
   `https://<workspace host>/api/auth/sso/callback/oidc`. An installation from before changes the one it had
   (`/api/auth/callback`) to this.
3. Write `deploy/.env` (never commit it). The keys:

   | Key | Value |
   | --- | --- |
   | `WORKSPACE_ROOT_DOMAIN` | the workspace's host, for example `workspace.lumenops.example`: the organization is served there. Point it at the app |
   | `WORKSPACE_SINGLE_ORG` | the organization's slug (default `workspace`): lower case letters, digits and `-`. It turns off self sign-up and the platform console |
   | `ORG_NAME` | the organization's name as people see it (default the slug) |
   | `PLATFORM_MASTER_KEY` | `openssl rand -base64 32`, see Platform secrets. An installation from before may leave it empty: its `CONNECTOR_MASTER_KEY` is then the master key. A connector with no stored key runs in sandbox mode; one whose key does not open fails with "the key does not open" and goes to the route's fallback |
   | `PLATFORM_MASTER_KEY_PREVIOUS` | only during a rotation: the old master key, until `pnpm org:rekey` has wrapped the organization's key again |
   | `SESSION_KEY` | a long random string: `openssl rand -base64 48` |
   | `HUB_URL` | the hub |
   | `HUB_APP_NAME`, `HUB_APP_SECRET`, `HUB_WEBHOOK_SECRET`, `HUB_PROJECT` | from step 1 (the app's name defaults to `creative-workspace`). Read by `migrate` alone, which seals them into the control plane |
   | `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | from step 2, if any: the import makes them the organization's OIDC connection, on. After that, an admin changes the connection on the Access screen; a later import sets it back to these values, so empty them once the Access screen holds the truth |
   | `CONNECTOR_MASTER_KEY`, `CONNECTOR_MASTER_KEY_PREVIOUS` | an installation from before: the keys its connector keys were sealed under. The import seals them again under the organization's key |
   | `EVO_HUB_TOKEN` | the workspace's ops identity: a token of an admin of the enterprise's hub projects. Only it creates a brand space's graph audience chat and takes people out of it, so without it a person removed from a space keeps reading the space's graph until `pnpm kg:sync` runs with it |
   | `MAILGUN_API_KEY`, `MAILGUN_DOMAIN`, `MAILGUN_API_URL`, `MAIL_FROM` | the invitation and password mail (see Mailgun above); a customer may use its own Mailgun domain |
   | `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | required, new random values: `openssl rand -hex 24` (the database password goes into a URL, so keep it to letters and digits). Without them `postgres` and `minio` refuse to start; MinIO wants 8 characters or more |
   | `MINIO_ROOT_USER` | the bucket's root user (default `workspace`) |
   | `S3_BUCKET` | the organization's bucket (default `workspace-media`) |
   | `S3_PUBLIC_ENDPOINT` | the address of MinIO's port 9000 that both browsers and the app container reach, for example `https://media.lumenops.example` behind the customer's load balancer |
   | `MINIO_BIND`, `APP_BIND`, `APP_PORT` | the interfaces the two published ports listen on (default `127.0.0.1`) |
   | `PRESET` | the preset directory under `presets/` to seed, for a first install |
   | `CONNECTOR_WEBHOOK_BASE` | optional: the https origin providers call back on when a long job ends; a callback only makes the worker poll the job now, the result is always read from the provider with the key. Without it the worker polls on its own schedule |
   | `CONNECTOR_WORKER` | `off` on a replica that should not run the long-job worker |
   | `RENDER_TOKEN` | required for MP4 export, a new random value of 16 characters or more (`openssl rand -hex 24`). The app and the render service both read it; without it `render` refuses to start and the Video screen's Export button stays off |
   | `RENDER_CONCURRENCY`, `RENDER_MAX_QUEUED`, `RENDER_TIMEOUT_MS` | optional: exports cut at once (1 or 2, default 1), exports that may wait (default 4; past it Export answers "queue full"), and the longest an export may run (default 900000 ms) |
   | `RENDER_MEDIA_HOSTS` | optional: the hosts the render service may read media from and write to, comma-separated (default `minio:9000`). Add the hosts of live video and voice connectors whose clips are played from their own addresses |

   A provider key can also be sealed from a secret store without a browser: `pnpm connector:key <connector> --by <login> < key`
   (stdin is the key, or a JSON object of the fields for a connector that takes several). It never prints the key; the
   approvals and the brand-space switch stay on the Connectors screen.

4. Check the file and start:

   ```bash
   docker compose -f deploy/docker-compose.vpc.yml config -q
   docker compose -f deploy/docker-compose.vpc.yml up -d --build
   docker compose -f deploy/docker-compose.vpc.yml logs migrate
   ```

5. `logs migrate` ends with the organization's address and, with an OIDC connection, the redirect URI the IdP must
   allow. An installation from before keeps its admins. On a new one, the first person signs in through the OIDC
   connection and is given the admin role once, after which admins invite and map groups on the Access screen:

   ```bash
   docker compose -f deploy/docker-compose.vpc.yml exec postgres \
     psql -U workspace -d workspace -c "UPDATE members SET workspace_role = 'admin' WHERE email = 'it@lumenops.example'"
   ```

6. Map each brand space to its hub project (`spaces.hub_project`) and add the members with their roles
   (`space_members`). A space with no hub project sends nothing to the hub: no DLP inspection, so no dispatch; its
   Curator replays run in the local sandbox and its brain does not sync.
   A Curator approval writes its lines into the crew's agent instructions on the hub as the Creative Director, and
   the hub lets only an admin of the project edit an agent: make the Creative Directors admins of the brand's hub
   project, or the approval applies the brain and the templates and names the agents an admin still has to update.

## Organizations (both modes)

The app serves many organizations from one deployment. Each has its own database and its own bucket; the control
plane (`CONTROL_DATABASE_URL`, its migrations under `drizzle-control/`) holds only their directory: slug, name,
status, bucket, hub app and hub project, and their secrets sealed under each organization's own data key (its
database URL with its role's password, its bucket key, its hub app and webhook secrets). No business data is there.
Each organization's database is owned by a role of its own, which no other database lets in (PUBLIC has no
CONNECT, the control plane's included, once `pnpm migrate --control` has run); its bucket is reached with an access
key whose policy names that bucket alone, and its media is presigned with that key. A request's organization comes from its host alone:
`<slug>.<root domain>` (in a private installation, the root domain is its one organization's). An unknown slug, an organization still verifying its email (`pending_verification`) and a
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

Add or update an organization, pointing it at a database that already exists and migrated by hand (`ORG_HUB_APP_SECRET` and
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

`migrate` runs again before the new `app` starts; a migration is applied once, and `pnpm org:import` changes nothing it
already did. Back the database up first
(below). Leave `PRESET` empty after the first install unless the preset itself changed: the seed upserts the preset's
rows and does not remove what the teams added.

### From a deployment of one organization (`pnpm org:import`)

A stack from before the control plane ran one organization from its environment: `DATABASE_URL`, `S3_BUCKET`, the hub
app `creative-workspace` with `HUB_APP_SECRET`, `HUB_WEBHOOK_SECRET`, `OIDC_*` for sign-in and `CONNECTOR_MASTER_KEY`.
`pnpm org:import` makes it an organization of the control plane and keeps every row:

- it makes the control plane's database (with `PROVISION_DATABASE_URL`) and migrates it;
- it migrates the organization's database: the migrations add the sign-in tables (Better Auth's users, accounts,
  sessions, TOTP, invitations, SSO connections) and a column to `members`, and change no row already there;
- it puts the organization in the directory with that database, that bucket, the same hub app name and its secrets,
  sealed under a new data key, active and approved;
- `OIDC_*` becomes the organization's OIDC connection, on;
- each member from before is marked to take their IdP's `sub` at their first SSO sign-in. The hub has always known them
  by that `sub` under the app `creative-workspace`, so that sign-in reaches their old hub login and their grants, and
  they see their spaces as before. Until then no other subject is sent for them, so a password given to such a member
  first cannot make the hub refuse (409) the login their `sub` holds;
- the connector keys and drive credentials sealed under `CONNECTOR_MASTER_KEY` are sealed again under the
  organization's key, so `PLATFORM_MASTER_KEY` can be a new value.

With the compose file: `git pull`, back up the database (below), add `WORKSPACE_ROOT_DOMAIN` (the host it was served
on), `WORKSPACE_SINGLE_ORG` and `PLATFORM_MASTER_KEY` to `deploy/.env`, keep the rest, and `up -d --build`: `migrate`
runs the import. Then change the redirect URI at the IdP to `https://<host>/api/auth/sso/callback/oidc`; until then the
SSO sign-in fails at the IdP and nothing else. By hand, from a checkout:

```bash
CONTROL_DATABASE_URL=... PROVISION_DATABASE_URL=... PLATFORM_MASTER_KEY=... SESSION_KEY=... \
  DATABASE_URL=... S3_BUCKET=... HUB_APP_SECRET=... HUB_WEBHOOK_SECRET=... \
  OIDC_ISSUER=... OIDC_CLIENT_ID=... OIDC_CLIENT_SECRET=... CONNECTOR_MASTER_KEY=... \
  pnpm org:import acme --name "Acme" [--hub-project acme]
```

It prints what it did and no secret. A slug a sign-up or another organization holds is refused. The same command
brings an installation of one organization into a SaaS control plane: leave `WORKSPACE_SINGLE_ORG` empty there, point
the IdP at `https://acme.<root domain>/api/auth/sso/callback/oidc` and the hub project's webhook at
`https://acme.<root domain>/api/webhooks/hub`.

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
  restore with `pg_restore -U workspace -d workspace --clean`. The control plane the same way (`control` in place of
  `workspace`); its secrets open only with `PLATFORM_MASTER_KEY`, which is kept elsewhere. In SaaS, every
  organization's database and the control plane.
- Media: mirror the bucket, `mc mirror local/workspace-media <backup target>`.

Keep at least one daily copy of each for 30 days.

## When something fails

| Symptom | Cause and action |
| --- | --- |
| `app` does not start, `migrate` exited non-zero | Read `logs migrate`; fix the database or the migration, then `up -d` again. |
| Sign-in loops back to the start page | `SESSION_KEY` changed, or the organization's OIDC connection is wrong or its redirect URI differs from the one the IdP allows (`/api/auth/sso/callback/oidc`, shown on the Access screen). |
| `migrate` exits with "this slug is held by a sign-up" or "another organization's" | `WORKSPACE_SINGLE_ORG` names a slug the control plane already gives another organization: choose another slug. |
| A member from before gets a new hub login | Their IdP sent another `sub` than the one the hub knows them by (a new IdP, or a changed claim): fix the IdP, or give the new login their grants on the hub. |
| "the hub refused" on a send or a sync | The person lacks a role on the hub project, or the organization's hub app secret was revoked (set it again with `pnpm org:import` or `pnpm org:add`). |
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
