# Deploying a hub for a client

A client of evo-agents runs a hub of its own, built from the same images as every other hub: its own database,
bucket, domain, GitHub sign-in and secrets, its own branding and features, and its own set of plugins. One hub serves
one client. The hub has no tenants; its projects keep the client's teams apart (`docs/hub.md`, section Projects and
who sees what). Nothing in the code changes for a client. What differs is set in three places: the operator's
variables in the platform's environment, the settings a hub admin makes in the hub, which its database keeps, and the
plugins, which a hub admin installs from the store or the operator builds into a child image.

`docs/hub.md`, section Deploying, is the reference for the images, the compose file and every variable. This page
puts them in order for a new instance. For a whole hub on one server, its database, blob store and proxy included, follow
[Host a hub on one machine](self-host.md).

## What an instance has of its own

| Part | Where it is set | Notes |
| --- | --- | --- |
| Postgres database | `EVO_HUB_DSN` | never shared between hubs: the schema, the plugin store, the settings and the audit trail belong to one hub |
| Blob bucket | `EVO_HUB_S3_ENDPOINT`, `EVO_HUB_S3_BUCKET`, its key and `EVO_HUB_S3_PROVIDER` | a bucket of its own on R2, another S3 service or SeaweedFS on the host, and a key limited to it (section The blob store) |
| Domain | `EVO_HUB_PUBLIC_URL` and the reverse proxy | `/v1` and `/mcp` to the api, everything else to the web |
| GitHub OAuth App | `EVO_HUB_GITHUB_CLIENT_ID`, `EVO_HUB_GITHUB_CLIENT_SECRET` | device flow on, callback `EVO_HUB_PUBLIC_URL` + `/v1/auth/web/callback` |
| Secrets | `EVO_HUB_SESSION_SECRET`, `EVO_HUB_SECRETS_KEY`, `EVO_HUB_PLUGIN_HOST_TOKEN` | generated for this hub, never copied from another |
| Hub admins | `EVO_HUB_ADMINS` | the client's GitHub logins |
| Trusted publishers | `EVO_HUB_PLUGIN_PUBLISHERS`, `EVO_HUB_PLUGIN_CORE_PUBLISHERS` | whose signed bundles this hub's store accepts |
| Branding and features | the hub (Administration, Branding and Features) | kept in the database with versions; `docs/hub.md`, section Branding and features |
| Isolated plugins | the hub's store, then each project | signed bundles; their backends run in the `plugins` service |
| Core plugins | the image | those evo-agents pins in `deploy/hub/core-plugins.txt`, a hub's own through two build variables, or a child image built FROM the hub's image (below) |

## The images

A client's hub runs a release: `EVO_HUB_VERSION=<version>` makes the compose file pull
`ghcr.io/maycuatroi1/evo-agents-hub:<version>` and `ghcr.io/maycuatroi1/evo-agents-hub-web:<version>`. The hub of
evo-agents itself runs main, built on its platform from the checkout; no image of main is published. A client's hub
stays on its release until the operator moves `EVO_HUB_VERSION` (`docs/hub.md`, section Operations: take a backup
first when the release has a migration). As it starts, the api turns off every installed plugin whose `engines` no
longer covers the release, and every hub admin who has signed in gets the notice `plugin_disabled`: run
`evo-agents hub plugin list` after an upgrade and upgrade those plugins.

## Dependencies from uv.lock

The hub's image installs the versions `uv.lock` holds, not what `pyproject.toml`'s ranges resolve to on the day of
the build. `deploy/hub/Dockerfile` runs `uv export --frozen` of the extras `hub-server`, `graphify`, `semantic`,
`ingest` and `entities`, pip installs that list with `--no-deps --require-hashes`, each file against its hash, then
installs evo-ak itself with `--no-deps`; `pip check` and `core_install check` follow, as before. A new release of a
dependency on PyPI therefore changes neither a hub built from source nor a published image until `uv.lock` names it,
and the ci jobs (`.github/workflows/ci.yml`) install from the same lock. The smoke test of `images.yml` compares
`pip freeze` of the image with `uv export --frozen` of those extras (`scripts/image_matches_lock.py`).

To move a dependency, change `uv.lock` and merge it:

```sh
uv lock --upgrade-package lumen-client       # that package alone, and what uv pulls along
uv lock --check                              # the lock matches pyproject.toml
uv export --frozen --all-extras --no-emit-project --no-dev -o locked.txt
uvx pip-audit -r locked.txt --require-hashes --disable-pip
```

A change of a range in `pyproject.toml` needs `uv lock` in the same commit: `--frozen` installs the lock as it is, and
the audit of a release (`docs/releases.md`, section The audit gate) fails on a lock that no longer matches.

## Core plugins in the image

Core plugins are Python packages that run in the hub's own processes (`docs/plugins.md`, section Core plugins). The
hub's image installs them into its virtualenv, `/opt/venv`, which the api, the worker and the `plugins` service
share, from two sources:

- **Pinned in evo-agents.** `deploy/hub/core-plugins.txt` holds the core plugins evo-agents ships with the hub, one
  wheel a line, `name==version --hash=sha256:<64 hex>`, installed from PyPI: today `evo-agents-core-plugins` 2.x, with
  telegram, chats, crm, pm, marketing, editorial and okr (`docs/plugins.md`, section Core plugins). Every image of a release and every build of main has
  them; no variable is needed.
- **A hub's own**, from two variables the build reads, in the environment compose reads (the platform's, or a `.env`
  next to `deploy/hub/docker-compose.yml`):

| Variable | Reaches the build as | Meaning |
| --- | --- | --- |
| `EVO_HUB_EXTRA_CORE_PLUGINS` | the build argument of the same name | requirements `name==version --hash=sha256:<64 hex>` (one hash or more), separated by spaces or line breaks; a token that does not start with `--hash=` starts the next requirement. The rules of an isolated backend's requirements: no option, URL, path, extra or marker. Name the plugin and every dependency of it the image lacks, since pip installs exactly these. evo-ak, a package the pinned file names, and a package the image has at another version are refused: a plugin may not change a library of the hub |
| `EVO_HUB_CORE_PLUGIN_INDEX_URL` | the build secret `core_plugin_index` | one or more URLs of a package index (PEP 503), separated by spaces, a credential in the URL if the index wants one; the first is the index, the others extra indexes. https, or http to localhost. Unset: PyPI |

For example, with a wheel Lumen publishes to a registry of its own:

```sh
EVO_HUB_EXTRA_CORE_PLUGINS="lumen-relay==1.0.0 --hash=sha256:<sha256 of the wheel>"
EVO_HUB_CORE_PLUGIN_INDEX_URL="https://deploy:<token>@registry.lumen.example/pypi/simple https://pypi.org/simple"
```

The hash is that of the wheel file: `pip hash dist/lumen_relay-1.0.0-py3-none-any.whl`, or `sha256sum` of it. pip
installs only a file with that hash, so a package of the same name on another index, PyPI included, cannot take its
place. Build by hand with the same two values:

```sh
EVO_HUB_CORE_PLUGIN_INDEX_URL="https://deploy:<token>@registry.lumen.example/pypi/simple" \
  docker build -f deploy/hub/Dockerfile --build-arg EVO_HUB_EXTRA_CORE_PLUGINS="lumen-relay==1.0.0 --hash=sha256:..." \
  --secret id=core_plugin_index,env=EVO_HUB_CORE_PLUGIN_INDEX_URL -t evo-agents-hub:local .
```

What the build does (`deploy/hub/Dockerfile`, with `evo_agents.plugins.core_install`):

1. It reads the pinned file and the variable by those rules and fails on the first line it refuses, naming it.
2. pip installs them with `--no-deps --require-hashes --only-binary=:all:`: exactly the lines given, each file against
   its hash, and never a source distribution, whose build would run the package's code in the build.
3. `pip check` fails on a dependency a plugin declares that the requirements left out, and
   `python -I -m evo_agents.plugins.core_install check` fails when a core plugin of the image would not load in the
   hub: an entry point of the group `evo_agents.plugins` that the hub leaves out (a wrong manifest, `engines` that do
   not cover the release, a core plugin API the plugin requires that this hub does not serve, an import that fails),
   or one name that two distributions declare. The build's log names the entry point, its distribution and version,
   and the reason. Both run on every build, with nothing installed too.

The index URL never reaches a layer of the image. The build reads the secret from a file that exists only while its
step runs, and hands the URLs to that one `pip` command as its environment; the command `index` of
`core_install` refuses a wrong URL without printing it. The requirements are a build argument, which `docker history` shows: they hold no secret.
Neither variable reaches a running container, since the compose file passes them to the build alone. CI builds the
image with a wheel from a local index that wants a fake credential, then checks that the hub loads the plugin and
that neither `docker history` nor any layer holds the credential (`tests/plugins/test_core_install_image.py`).

A core plugin from outside evo-agents has the limits a child image's has (below): no `tables` in the hub's chain and
no native `pages`. It brings its own tables and its own pages instead (next section).

### The tables and pages of a core plugin

A core plugin of API 1.3 carries its tables in its own package (`schema` of its manifest, `docs/plugins.md`, section
Core plugins): a MetaData, a chain of Alembic revisions and the tables it adopts. The api and the worker migrate as
they start, and `evo-agents hub migrate` does the same on its own: the hub's chain first, then each installed plugin's
chain, under the same advisory lock, each in a transaction of its own, recorded in the plugin's version table
`alembic_version_<id, - made _>`. A plugin's chain that does not read, or a revision of it that fails, is logged with
the plugin's id and left as it was, nothing of it committed; the hub starts, and the plugin's routes then find their
tables missing. Two options look at one chain:

```sh
evo-agents hub migrate --status                       # each chain: version table, recorded revision, at head or behind
evo-agents hub migrate --plugin northwind-ledger      # that plugin's chain alone, on a hub already at head
```

`--status` changes nothing and exits 1 when a chain is behind its head or does not read, so a deploy script can check
it after an upgrade. `--plugin` fails with the plugin's error instead of logging it, the way to retry one chain after
fixing it. A plugin that moved out of evo-agents adopts the tables the hub's older chain made: its first revision
compares them with its metadata and takes them without changing a row, or fails naming each difference. Removing the
plugin from the image keeps its tables and version table; installing it again resumes its chain where it stood. Going
back to an older release of a plugin whose chain is ahead is refused, as for the hub: restore a backup.

A core plugin's pages are files of its package (`ui` of its manifest), framed by the hub's web in the same sandbox as
an isolated plugin's, with the hub's UI kit (`/v1/plugin-ui/kit/1/`), so the web image needs no rebuild for them. Its
commands of the CLI come from the hub too (`GET /v1/cli/plugins`): members' CLIs pick them up on their next `hub`
command that names one.

### A hub built from source with Auto Deploy

On a platform that clones the repository and runs `docker compose up -d --build` on each push of main, such as
Dokploy with Auto Deploy (or `run --rm deployer`, Deploying without downtime, below):

1. Set `EVO_HUB_EXTRA_CORE_PLUGINS` and `EVO_HUB_CORE_PLUGIN_INDEX_URL` in the environment of the compose app. For a
   private registry, give the URL a token that only reads its packages.
2. Deploy again. From then on each build of main the platform starts installs the plugins as well; no override file
   and no compose command of its own.
3. To upgrade a plugin, change its version and hash in the variable and deploy by hand: changing a variable is no
   push, so nothing builds on its own.
4. To remove it, clear both variables and deploy again.
5. When main changes the core plugin API, a build fails at `check` until the variable names a release of the plugin
   that requires the new API.

Such a build passes no `EVO_HUB_COMMIT`; the Dockerfile then reads the commit from git's HEAD in the platform's clone
(`deploy/hub/head_commit.py`, which needs no git in the image), so `/v1/health` reads the commit the platform built.
A context without `.git` gives `commit: null`, and the hub tells whether it runs behind nightly by its package
version (Is the hub behind nightly, below). A build that knows its commit can pass it, which wins:
`docker build -f deploy/hub/Dockerfile --build-arg EVO_HUB_COMMIT=$(git rev-parse HEAD) .`, as the images workflow
does.

The platform's admins can read the token in the app's environment; the image never holds it. A build secret taken
from an environment variable needs a Docker Compose whose top-level `secrets` take `environment`.

### A hub run outside Docker

A hub that runs `evo-agents hub serve` from a pip install installs the pinned plugins after evo-ak, from the checkout
of the same commit, then a hub's own by the same rules, and checks them:

```sh
pip install --no-deps --require-hashes --only-binary=:all: -r deploy/hub/core-plugins.txt
EVO_HUB_EXTRA_CORE_PLUGINS="lumen-relay==1.0.0 --hash=sha256:..." \
  python -I -m evo_agents.plugins.core_install extra deploy/hub/core-plugins.txt > extra-core-plugins.txt
pip install --no-deps --require-hashes --only-binary=:all: -r extra-core-plugins.txt
python -I -m evo_agents.plugins.core_install check
```

evo-ak has no extra that installs the pinned plugins: the pinned file is the one place that says which of their
versions runs on that commit.

## Deploying without downtime

`docker compose up -d --build` stops each container whose image or configuration changed before it starts the new
one: the proxy has no target for the seconds between, and the requests under way end with the old process. The
service `deployer` of `deploy/hub/docker-compose.yml` replaces api, web and plugins without dropping a
request. It runs `deploy/hub/rollout.sh` in the Docker CLI image, pinned by digest, with the
Docker socket and the checkout mounted, and lives only while the deploy runs:

1. `docker compose build`, as `--build` does.
2. For each of those services: start a new container beside the old one (`up -d --no-recreate --scale`), with the
   same labels, so the same proxy routers, and the same network aliases (`evo-agents-hub-api`,
   `evo-agents-hub-web`, `evo-agents-hub-plugins`). Wait until Docker reports it healthy: the proxy routes only to
   a healthy container, so the new one takes traffic once its `GET /v1/health/ready` answers 200. Then drain the old
   one (its healthcheck fails and the proxy drops it), wait the settle time (5 s), and stop it within its
   `stop_grace_period`, so the requests under way end.
3. worker-kg is rolled the same way, except for the old one: it is sent `USR1`, which makes it stop taking
   jobs and end its running builds, and the script neither waits for it nor stops it (the table below).
4. `up -d --no-deps --remove-orphans` for the other services: worker, deliver and the rest are recreated as before.

A new container that is not healthy within its `start_period` plus 60 s is removed, the old one keeps serving, and
the deploy exits 1 with the new container's last log lines. Nothing past that service runs.

What each service asks for is written as labels in the compose file, and the script reads them from the containers:

| Label | On | What it does |
|---|---|---|
| `evo-agents.rollout.drain=signal:USR1` | api | drain by the signal: `/v1/health/ready` then answers 503 while the process keeps serving |
| `evo-agents.rollout.drain=exec:touch /tmp/drain` | web | drain by a file its healthcheck reads; its healthcheck runs every 10 s, so the old web leaves the proxy within about 30 s |
| `evo-agents.rollout.retire=detach` | worker-kg | after the drain signal the old container is not stopped: its restart policy is set to `no`, it is renamed with the suffix `-ending`, and it ends itself once its builds end. The next roll removes it. While one `-ending` container still runs, or when the host's available memory less 1 GiB is below what the old containers hold, the old ones are stopped as a service without the label (a build past the 25 s grace is recorded stopped and queued again) |
| `evo-agents.rollout.memory-env=<NAME>` | none | before the second copy starts, compare the host's `MemAvailable` less 1 GiB with the old copy's resident memory; when short, the new copy starts with `<NAME>` set to what fits, and the deploy logs it. The api carries none: it maps the graph files the old api maps and holds no copy of a graph |
| `evo-agents.rollout.migrations=evo_agents/hub/migrations/versions` | api | a revision of this commit that the running api lacks and that sets `EXPAND_ONLY_EXCEPTION` (AGENTS.md, section Migrations): the old code cannot run on that schema, so the api takes the recreate path, stop then start |

A service without a drain label, plugins, which api and worker reach by name, leaves DNS once its new container
starts and stops after the settle time. While two apis run, both map the files of the projects searched most, and the gateway's sync round
runs in one of them at a time (a Postgres advisory lock).

### Turning it on in Dokploy

Dokploy runs `docker compose -p <app> -f <compose path> up -d --build --remove-orphans` unless the app's Command
field (Advanced, Command) holds another. The field accepts only `docker compose` commands joined by `&&`: no `;`,
`|`, `$` or newline. Set it to:

```sh
docker compose -p <app> -f ./deploy/hub/docker-compose.yml run --rm deployer
```

where `<app>` is the app name Dokploy shows for the compose app (it is the compose project). The deployer takes the
project, the compose files and the env file from the labels compose sets on its own container, so the command
needs no other argument. Options of the script follow `deployer`, such as `run --rm deployer --ready-timeout 600`.

To go back to the default, clear the Command field and save: the next deploy runs `up -d --build` again.

The first deploy through the deployer:

- The running api, from before this change, may not drain on `USR1`. The script reads the drain label from the old
  container, which has none yet, so it stops the old api after the settle time without a drain.
- The Docker Compose in the deployer image may compute another configuration hash than the host's. Each service
  not rolled out is then recreated once; deploys after it, all through the deployer, find the hashes equal.

### On another compose host

Without Dokploy, run the deployer the same way from the checkout, with the project name the hub runs under:

```sh
docker compose -p evo-hub -f deploy/hub/docker-compose.yml run --rm deployer
```

or the script itself on the host, which needs a POSIX shell and the Docker CLI with compose, and takes `-p`, `-f`
and `--env-file` as `docker compose` does:

```sh
sh deploy/hub/rollout.sh -p evo-hub -f deploy/hub/docker-compose.yml
sh deploy/hub/rollout.sh --help   # --service, --recreate, --no-build, --only, --ready-timeout, --settle, ...
```

`--recreate api` forces the recreate path for one deploy. A host whose proxy is not Traefik must route only to
healthy containers as well, or the new container takes requests before it is ready. `docker compose up -d` still
works as before on any host, and a hub on `single.yml` keeps it.

## A child image

Most clients need none. Isolated plugins come through the store, branding and features through the hub, and a hub
built from source gets its own core plugins through the two variables above. Build a child image only to add core
plugins to the image of a release that compose pulls, or files the hub's image lacks, such as a company's CA
certificate. It starts FROM the hub's image of one release and changes nothing of evo-agents:

```dockerfile
# The hub image of one evo-agents release, with Acme's core plugin.
ARG EVO_HUB_VERSION
FROM ghcr.io/maycuatroi1/evo-agents-hub:${EVO_HUB_VERSION}
USER root
COPY wheels/ /tmp/wheels/
RUN /opt/venv/bin/pip install --no-cache-dir --no-index --find-links /tmp/wheels acme-hub-notices==1.4.0 \
    && rm -rf /tmp/wheels \
    && /opt/venv/bin/evo-agents --version \
    && /opt/venv/bin/python -I -m evo_agents.plugins.core_install check
USER hub:hub
```

```sh
docker build --build-arg EVO_HUB_VERSION=<version> -t registry.acme.example/acme-hub:<version>-1 .
```

- The base image keeps its virtual environment at `/opt/venv` and runs as the user `hub`. Install into that
  environment and end on `USER hub:hub`, so the api and the worker run as before; the compose file starts the
  `plugins` service as root itself.
- A core plugin names its manifest in the entry point group `evo_agents.plugins` (`docs/plugins.md`, section Core
  plugins). Installing it is what trusts it: nothing signs it and the store does not check it, so install it from
  wheels you reviewed, pinned, without an index.
- The last line, `core_install check`, fails the build when a core plugin of the image would not load in the hub,
  naming it and why (section Core plugins in the image). A base image older than the module lacks it: leave the line
  out there.
- A core plugin from outside evo-agents contributes channels, routes, MCP tools, jobs and events, but no `tables` and
  no native `pages`: those are the hub's chain of migrations and the web image's build, which are in evo-agents. It
  carries its own tables and chain (`schema`) and framed pages (`ui`) instead, which need no rebuild of the hub's
  images (section The tables and pages of a core plugin).
- Pin the base by digest as well (`FROM ghcr.io/maycuatroi1/evo-agents-hub:<version>@sha256:...`) so that a rebuild
  takes the same bytes.

The child image replaces the hub's image for the api, the worker and the plugins service; the web image stays
evo-agents'. An override file next to the compose file names it, and drops the build so that compose pulls it:

```yaml
# docker-compose.acme.yml
services:
  api:
    image: registry.acme.example/acme-hub:${ACME_HUB_TAG:?}
    build: !reset null
  worker:
    image: registry.acme.example/acme-hub:${ACME_HUB_TAG:?}
    build: !reset null
  plugins:
    image: registry.acme.example/acme-hub:${ACME_HUB_TAG:?}
    build: !reset null
```

```sh
docker compose -f deploy/hub/docker-compose.yml -f docker-compose.acme.yml up -d   # never --build here
```

## The operator's variables

Start from `deploy/hub/.env.example` and set every value in the platform's environment, never in a committed file.

1. **The hub itself.** `EVO_HUB_VERSION`, `EVO_HUB_DSN`, `EVO_HUB_ADMINS`, the GitHub OAuth App's client id and
   secret, `EVO_HUB_SESSION_SECRET`, `EVO_HUB_PUBLIC_URL` and the four `EVO_HUB_S3_*` variables, which the branding's
   logo and favicon and the plugin store need too. `EVO_HUB_SECRETS_KEY` seals the credentials of runs and the secret
   fields of plugins' config; without it, setting either answers 503.
2. **The publishers it trusts.** `EVO_HUB_PLUGIN_PUBLISHERS` is a comma-separated list of `ID=sigstore:...` and
   `ID=ed25519:...` entries, several for one id if need be. A Sigstore entry names the GitHub Actions workflow that
   signs the publisher's bundles, `OWNER/REPO/.github/workflows/FILE.yml`; an Ed25519 entry names a public key, 32
   bytes in base64, for a hub that cannot reach Sigstore. Unset, the hub trusts nobody and refuses every bundle.
   `EVO_HUB_PLUGIN_CORE_PUBLISHERS` lists the ids among them that may publish core plugins.

   ```sh
   EVO_HUB_PLUGIN_PUBLISHERS=acme=sigstore:acme/hub-plugins/.github/workflows/release.yml,acme=ed25519:<public key>
   ```

3. **The plugin host.** `EVO_HUB_PLUGIN_HOST_TOKEN` is a secret the api, the worker and the `plugins` service share,
   at least 32 random characters (`python -c 'import secrets; print(secrets.token_urlsafe(32))'`); the hub refuses a
   value an example ever showed. `EVO_HUB_PLUGIN_HOST_URL` takes the value of `.env.example`,
   `http://evo-agents-hub-plugins:8090`, the service's alias on the stack's own network. `EVO_HUB_PLUGINS_CPUS`,
   `EVO_HUB_PLUGINS_MEMORY` and `EVO_HUB_PLUGINS_PIDS` cap every backend together (default `1`, `2g` and `2048`: fifteen backends at their own limit of 128 processes
   leave 128 to the host).
   Without the token and the URL the hub runs, the store and core plugins work, and no isolated backend starts.
4. **What the client uses besides**: the GitHub App that gives runs their tokens, the Curator's App, Telegram and
   Sentry, each as `docs/hub.md` says, and push to browsers and phones (next section).

The `plugins` service runs as root with only the capabilities SETUID, SETGID, CHOWN and KILL, so that each backend
gets a user of its own (`docs/plugins.md`, section Where a backend runs). A platform that allows neither root nor
added capabilities still runs the hub, but the host then refuses to start any backend, and isolated plugins stay
down; `--allow-shared-user`, which lifts that, is for a developer's machine only.

## Push to browsers and phones

A hub pushes the notifications of the interrupt tier, such as a question an agent asks a member, to the member's
browsers and phones (`docs/notifications.md`, Push to devices). Each of its three senders is optional and turns on with
its own variables, which the api and the worker both read; without them that sender is off, `GET /v1/push/config`
says so, and the rest of the notifications, the web and Telegram included, go on. A malformed value stops the hub at
start with a message that names the variable and never shows the key. Every value here is a secret: keep it in the
platform's environment and a copy in the operator's secret store, never in a committed file.

| Sender | Variables | What they are |
| --- | --- | --- |
| Web Push, to browsers (Chrome, Firefox, Edge, Safari, and a web app on an iPhone's Home Screen) | `EVO_HUB_VAPID_PRIVATE_KEY`, `EVO_HUB_VAPID_SUBJECT` | the hub's VAPID key, the private key of a P-256 key pair in base64url, 43 characters; and where a push service may reach the operator, `mailto:` or `https:`, `EVO_HUB_PUBLIC_URL` when unset |
| APNs, to the hub's app on an iPhone or iPad | `EVO_HUB_APNS_KEY_ID`, `EVO_HUB_APNS_TEAM_ID`, `EVO_HUB_APNS_PRIVATE_KEY` | an APNs authentication key of the Apple Developer account (Certificates, Identifiers & Profiles, Keys): its Key ID and the account's Team ID, 10 characters of `A-Z` and `0-9` each, and the `.p8` file Apple lets you download once, a P-256 key in PEM where `\n` may stand for each line break. A device brings its app's topic and whether it is sandbox or production, so one key serves both |
| FCM, to the hub's app on an Android phone | `EVO_HUB_FCM_SERVICE_ACCOUNT` | the JSON key file of a service account of the app's Firebase project that may send messages (Firebase console, Project settings, Service accounts), on one line (`jq -c . key.json`) or in base64 (`base64 < key.json`) |

**Making the VAPID key.** The hub derives the public key, which browsers subscribe with, from the private one, so only
the private key is set. Make it once for the hub, on any machine with Python and `cryptography` (the hub's image has
both):

```sh
python -c 'import base64; from cryptography.hazmat.primitives.asymmetric import ec; k = ec.generate_private_key(ec.SECP256R1()); print(base64.urlsafe_b64encode(k.private_numbers().private_value.to_bytes(32, "big")).decode().rstrip("="))'
```

`npx web-push generate-vapid-keys` does the same: its private key is the value, and its public key is what
`GET /v1/push/config` will answer as `vapid_public_key`. Set the value in the environment of the api and the worker,
restart both, and check that `GET /v1/push/config` answers `"webpush": true`.

**Keep the key.** A browser's subscription is bound to the key it subscribed with: every push service refuses a push
signed with another one. A new key therefore leaves every member's browsers without push, silently on their side,
until each member turns push on again in each browser (`/settings/notifications`, which subscribes again with the
new key). The hub keeps the devices, since a push service's refusal other than 404 or 410 fails a delivery and keeps
its device, so the old subscriptions linger in the members' lists until they are removed or replaced. Change the key
only when it leaked, and tell the members when you do. Two hubs never share a key: each makes its own. The APNs key and
the FCM service account can be replaced without that cost, since a device's token does not depend on them; revoke the
old one at Apple or Google once the hub runs with the new one.

## The event bus and the cache

Both are optional. Without them the hub sends what a commit stores for a plugin, a channel or a bridged group chat
through its jobs, which take from a few seconds to a minute or more, and caches in each api process's memory. With the
event bus (RabbitMQ) the same events go out within seconds of their commit, and a run or an agent's turn queued in one
api process wakes the claim waiting in another; with Redis, the api processes share one cache and one count of
refused joins (`docs/hub.md`, sections Event bus and Cache).

The compose file runs both under the profile `bus`, beside `deliver`, the process that relays and consumes the bus
(`evo-agents hub deliver`). A deploy without the profile starts the same services as before. The three services join
the stack's own network and publish no port: only the stack's services reach them, by the aliases
`evo-agents-hub-rabbitmq` and `evo-agents-hub-redis`. RabbitMQ keeps its queues on the volume `rabbitmq-data`; Redis
keeps nothing on disk, holds at most `EVO_HUB_REDIS_MAXMEMORY` (default `256mb`) and drops the least recently used
keys when full, so a restart only empties the cache.

To turn them on:

1. Generate two passwords (`python -c 'import secrets; print(secrets.token_urlsafe(32))'`) and set them in the
   platform's environment as `EVO_HUB_RABBITMQ_PASSWORD` and `EVO_HUB_REDIS_PASSWORD`. Each service refuses to start
   without its own; no file holds a default.
2. Set the URLs the hub reads, with the same passwords:

   ```sh
   EVO_HUB_BROKER_URL=amqp://hub:<rabbitmq password>@evo-agents-hub-rabbitmq:5672/
   EVO_HUB_REDIS_URL=redis://:<redis password>@evo-agents-hub-redis:6379/0
   ```

   One alone works too: the broker without Redis, or Redis without the broker (then `deliver` is not needed).
3. Deploy with the profile: `docker compose --profile bus up -d`, or `COMPOSE_PROFILES=bus` in the platform's
   environment, which the platform's own `docker compose up -d --build` then reads.
4. Check `GET /v1/health`: `broker` and `cache` read `ok`. `off` means the hub did not get the URL; `error` means it
   got the URL but cannot reach the service, or the password is wrong. Either `error` leaves `status` ok, since the
   hub keeps working without them, only slower.

To turn them off, empty `EVO_HUB_BROKER_URL` and `EVO_HUB_REDIS_URL`, deploy again, then stop the profile's services
(`docker compose --profile bus stop rabbitmq redis deliver`) and drop `COMPOSE_PROFILES`. Nothing is lost:
Postgres holds every delivery's state, and the jobs deliver what the bus had not. `/v1/health` then reads `off` for
both. The volume `rabbitmq-data` may be removed once the services are gone.

## Starting and setting it up

1. Start the stack and check `GET /v1/health`: `status` ok, `db` ok, `r2` ok, and the schema of the release.
2. A hub admin signs in from a machine with `evo-agents hub login --url https://hub.acme.example`, registers the
   client's projects (`evo-agents hub project register` in each harness) and grants its people their roles
   (`evo-agents hub admin grant`).
3. The hub admin sets the branding and turns off the features the client does not use, in Administration, Branding
   and Features, or through `/v1/admin/branding` and `/v1/admin/features` (`docs/hub.md`, section Branding and
   features). Each change is a version that a rollback undoes.
4. The hub admin installs the plugins (next section).

## Is the hub behind nightly

`GET /v1/health` says which build the hub runs and how it stands against the tag nightly, which the job
`hub.read_nightly` reads every minute (`evo_agents.hub.server.health` describes every field):

```json
{
  "version": "0.78.3",
  "commit": null,
  "nightly": {"commit": "9f3e2a1c...", "version": "0.79.0", "read_at": "2026-12-04T02:00:41Z"},
  "behind_nightly": true,
  "behind_nightly_since": "2026-12-03T02:00:12Z"
}
```

- `version` is the package version the hub runs; `commit` the commit its image was built from, null when the build
  neither passed `EVO_HUB_COMMIT` nor had git's HEAD in its context (`deploy/hub/head_commit.py`).
- `nightly` is null until the hub read the tag once; its `version` is null until it read `evo_agents/__init__.py` at
  that commit, which it does once a commit.
- `behind_nightly` is null while either is unread. With a commit it is true when nightly is another commit whose
  version is not older; without one, when nightly's version is newer than the hub's. A hub ahead of nightly (main
  deployed before the tag moved) is not behind.
- `behind_nightly_since` is when a read first found the hub behind.

None of them fails `status`. Once the hub has run behind for 24 hours, each hub admin who has signed in gets one notice
`hub_behind` in the Inbox, naming the version the hub runs and nightly's (`docs/notifications.md`). It is not repeated
while the hub stays behind; the first read that finds the hub caught up marks it read. The hub never deploys itself:
deploy nightly the way the hub is deployed, and the notice closes on its own within a minute of the new build.

## Installing plugins

A publisher's CI packs and signs each bundle (`docs/plugins.md`, section Signing in CI), and keeps the bundle and its
`.sigstore.json` (or `.sig.json`) together. With the publisher in `EVO_HUB_PLUGIN_PUBLISHERS`, a hub admin publishes
and installs the plugin, and an admin of each project that wants it enables it there:

```sh
evo-agents hub plugin publish sandbox-0.1.0.tar.gz        # the signature file beside it; a refusal names its reason
evo-agents hub plugin install sandbox                     # the newest version that runs on this release
evo-agents hub plugin config sandbox --instance --set greeting=hello          # the hub's own layer, if it takes one
evo-agents hub plugin enable sandbox --project acme-web   # prints the permissions it asks for, then grants them
evo-agents hub plugin config sandbox --project acme-web --set greeting=hi
printf %s "$API_TOKEN" | evo-agents hub plugin config sandbox --project acme-web --secret api_token
evo-agents hub plugin show sandbox                        # versions, signers, what it asks for
curl -fsS -H "authorization: bearer $(cat ~/.evo/hub/token)" https://hub.acme.example/v1/plugins/sandbox/backend
```

The web does the same in Administration, Plugins (the store, the trusted publishers, the upgrades waiting) and on
each project's Plugins page (enabling with the consent screen, and the config form). A refused bundle answers 422
with its reason in parentheses: `unsigned`, `altered`, `untrusted` (a publisher, workflow or key the operator did not
list), `invalid`, `incompatible` or `malformed`. A new version is published and then upgraded to with
`evo-agents hub plugin upgrade`. When the new version asks for more permissions, the plugin keeps what each project
granted before, and the new ones wait under `pending` until an admin of the project enables the plugin again.

## The blob store

The hub keeps every file (skill and plugin bundles, built graphs, run logs and outputs, attachments, transcripts) in
one bucket behind an S3 API. Four variables name it, `EVO_HUB_S3_ENDPOINT`, `EVO_HUB_S3_BUCKET`,
`EVO_HUB_S3_ACCESS_KEY_ID` and `EVO_HUB_S3_SECRET_ACCESS_KEY`, and `EVO_HUB_S3_PROVIDER` says which service it is:

| Provider | Endpoint | Region signed for | Addressing |
| --- | --- | --- | --- |
| `r2` (default) | `https://<account id>.r2.cloudflarestorage.com` | `auto` | path |
| `aws` | `https://s3.<region>.amazonaws.com` | read from the endpoint | virtual (`<bucket>.s3...`) |
| `gcs` | `https://storage.googleapis.com`, with HMAC keys | `auto` | path, deletes one key a call |
| `b2` | `https://s3.<region>.backblazeb2.com` | read from the endpoint | path |
| `minio`, `seaweedfs` | the server's own address | `us-east-1` | path |
| `other` | any other S3 API | `us-east-1` | path |

`EVO_HUB_S3_REGION` and `EVO_HUB_S3_ADDRESSING_STYLE` (`path` or `virtual`) override the provider's. Clients (workers,
the CLI) download and upload through presigned URLs that name `EVO_HUB_S3_ENDPOINT`, so it must be an address they
reach; `EVO_HUB_S3_INTERNAL_ENDPOINT` is where the api and the worker call the same store when they have a shorter
way to it. The web goes through the api and needs no CORS rule.

Before pointing a hub at a store, check it from a machine that reaches it as the hub does:

```sh
evo-agents hub storage check --env new-store.env            # add --create-bucket on a store with no bucket yet
```

`new-store.env` holds the `EVO_HUB_S3_*` lines, so no key goes on the command line. The check puts one object of
random bytes through a presigned PUT, copies it, hashes it, reads it through a presigned GET and a range, lists it and
deletes it, and prints each step with its time. A step that fails names the S3 error. R2 and SeaweedFS 4.48 pass
it; the `aws`, `gcs`, `b2` and `minio` presets follow those services' documentation and have not been tried here.

### A blob store on the host

A hub with no S3 service runs SeaweedFS beside it, its bytes on the volume `seaweedfs-data`:

```sh
docker compose -f deploy/hub/docker-compose.yml -f deploy/hub/docker-compose.seaweedfs.yml up -d
```

The overlay adds three services. `seaweedfs` holds the data and is on an internal network that only `s3` joins, since
its own ports check no credential. `s3` is SeaweedFS's S3 gateway, with the hub's key pair as its one identity, on a
network it shares with `api` and `worker` and never with `plugins` or `web`. `storage-init` runs
`hub storage check --create-bucket` at every `up`, so the api starts only on a store that works; it needs an image
whose CLI has `hub storage` (`docker run --rm <image> evo-agents hub storage -h`), the first release after 0.54.4. Set the four `EVO_HUB_S3_*` variables as for any store, with a key pair you generate
(`python -c 'import secrets; print(secrets.token_hex(20))'` for each), and `EVO_HUB_S3_ENDPOINT` the public address
of the gateway: a domain of the reverse proxy forwarding to it, Host header unchanged, since SigV4 signs the host.
The gateway's port is published on `EVO_HUB_SEAWEEDFS_BIND:EVO_HUB_SEAWEEDFS_PORT` (`127.0.0.1:8333`) for a proxy on
the same machine. The overlay sets `EVO_HUB_S3_PROVIDER=seaweedfs` and
`EVO_HUB_S3_INTERNAL_ENDPOINT=http://evo-agents-hub-s3:8333`. Back up `seaweedfs-data` with the database: nothing
rebuilds it.

### Moving the blob store

Blobs are named by their SHA-256 and never change, so a copy can run while the hub serves, and run again:

1. Create the new bucket and a key limited to it, write its variables to `new-store.env`, and run
   `evo-agents hub storage check --env new-store.env`.
2. With the hub's current variables in the environment (or in `old-store.env`, passed as `--from`), copy:
   `evo-agents hub storage migrate --to new-store.env`. It lists `blobs/sha256/` in the source, skips each blob the
   target holds with the same size, and streams the rest through SHA-256 before writing them: a source object whose
   bytes do not match its name is printed as `FAILED` and not copied. `--dry-run` counts first; `--parallel` (default
   8) sets how many blobs move at once; `--verify` hashes the target's copies too. The last line is a JSON summary,
   and the exit status is 1 when a blob failed.
3. Point the hub's `EVO_HUB_S3_*` variables at the new store and redeploy api and worker.
4. Run the same `migrate` again, from the old store: it copies only the blobs written between step 2 and the
   redeploy. An upload a client started on the old store before the switch fails at its commit, and the client
   uploads again.
5. Keep the old bucket until `/v1/health` reports `r2: ok` and a few downloads work, then delete it.

The files core plugins keep under `plugin-files/` (docs/plugins.md, The core plugin API) are named by the plugin, not
by their hash, and `migrate` does not copy them: copy that folder with the store's own tool, such as `rclone copy` or
`aws s3 sync`, after step 4.

## Deploys that drop no request

The deployer (section Deploying without downtime) keeps api, web and plugins up across a deploy: the new api starts
beside the old one and takes traffic once `GET /v1/health/ready` answers 200. Three paths still stop the api before
the new one listens: a deploy that runs `docker compose up -d --build` (the platform's default command, and every
hub on `docker-compose.single.yml`), the recreate path of a revision marked `EXPAND_ONLY_EXCEPTION`, and
`--recreate api`. Docker Compose stops every container it recreates before it starts any new one (measured with
Compose 2.40: `deploy.update_config.order: start-first` is read by Swarm alone), so on those paths the api is down
from the moment the old one stops until the new one listens. Four things keep that gap from dropping a request:

1. **The proxy holds `/v1` and `/mcp` while no api answers.** A request that finds no api (the name does not resolve,
   or the connection is refused) is sent again until an api takes it, for about three minutes. With Dokploy, add the
   file `deploy/hub/traefik/evo-agents-hub-api.yml` to Traefik's dynamic configuration (Traefik > File System,
   `dynamic/evo-agents-hub-api.yml`) with the hub's domain in its rule, and keep the domain on the panel for the
   certificate and the web. The route names the api by its alias on the platform network,
   `EVO_HUB_API_ROUTE_ALIAS` (`evo-agents-hub-api`; a second hub on the same host sets one of its own), so it
   outlives the container, where the panel's route goes with it. The Caddy of `docker-compose.single.yml` does the
   same with `lb_try_duration 180s` (`deploy/hub/Caddyfile`).
2. **The new api is ready once it opened the warm graph files.** The api listens as soon as it migrated and opened
   its pools, and `/v1/health/ready` answers 503 until it opened the graph files of the projects searched in the last
   week, seconds when worker-kg wrote them, or `kg_coordinator.WARM_DEADLINE` (240 s) passed while it wrote a missing
   one (docs/hub.md, section Health); a file that does not open does not keep it from serving. A KG call for a graph
   still opening waits up to 20 s, then answers 503 with `Retry-After` and the time the opening has left, while the
   hub's other routes answer.
3. **The old api drains.** At SIGTERM uvicorn stops taking connections and gives the requests in flight 10 s
   (`stop_grace_period` 15 s), and the claims of workers waiting in it end at once without a run
   (`RunWakeups.drain`): no run is leased by a process that stops, and the workers claim again, held by the proxy
   until the new api takes them.
4. **Builds finish.** A deploy through the deployer sends the old worker-kg `USR1` (`DRAIN_SIGNAL`): it takes no new
   job and gives each running build up to `KG_DRAIN_GRACE` (45 min, past the longest build, about 35 min) while the
   new worker-kg, started beside it, takes the queue. The old one ends itself and exits 0, and the container is not
   started again. A project's builds hold its lock, so the new worker-kg builds that project only once the old
   build ended. A SIGTERM during the drain gives the builds the 25 s below. A build seen to be cut by a deploy in the
   2026-12-19 to 12-20 window (28 of 52 failed builds, each queued again, each starting over at 20 to 33 minutes)
   is what this removes; a build with no heartbeat for 120 s without a deploy is another cause.

   Without the deployer (a plain `up -d`), and when a drain is still running at the next deploy, the old worker-kg
   gets the stop below: worker-kg gives a running build `KG_SHUTDOWN_GRACE` (25 s) after SIGTERM
   (`stop_grace_period` 40 s); a build past it is recorded stopped and queued again, never lost, and keeping it short
   keeps the api's gap short, since the api starts only once worker-kg stopped. The stopped build keeps the seconds of
   each stage it ran and the stage it was in (`stages` of `evo-agents hub kg builds --json`, docs/hub.md, section
   Memories, skills and knowledge graphs), which says how much work a deploy cost it.

The route of item 1 names the api by DNS and reads no healthcheck. During a rollout by the deployer the alias names
both apis, so the route may send a request to the new api before it is ready, which serves it (a KG call waits for
its graph as in item 2), or to the old one while it drains, which still serves until it stops. A hub that always
deploys through the deployer and never takes the recreate path can leave the route out; the panel's route then
follows the healthchecks alone.

Decision (2026-12-04, plan hub-image-locked-and-patched, step 5): the deployer of #960 (`deploy/hub/rollout.sh`,
`/v1/health/ready`, expand-only migrations) is how a deploy keeps the api up; the hold of item 1 and the drain of
items 3 and 4 cover only the paths where the api still stops first. Step 4 of the plan had the api listen only after
a blocking warm of at most `READY_WAIT` (60 s) and kept `/v1/health/live` as the healthcheck; that is dropped for
the ready gate, so one mechanism, not two, decides when an api takes traffic, and the api listens (and answers
`/v1/health/live`) from its start. Step 4 rejected a second api for its memory; the deployer answers that with
`EVO_HUB_KG_WARM_BYTES`, which caps the new api's warm when the host lacks the memory of two.

What it does not cover: a client whose own timeout is shorter than the gap fails on its side (Cloudflare closes a
proxied request at 100 s); a websocket or a stream open on the old api is closed, and the web terminal and a
worker's stream connect again; a build longer than the grace starts over.

Measure a deploy with `scripts/deploy_probe.py`, started before it: it probes `/v1/health/live` and an authenticated
read route every second and prints the 5xx, connection errors, lost claims and switch time as JSON.

```sh
EVO_HUB_TOKEN=... python scripts/deploy_probe.py --url https://hub.lumenops.example --duration 600 > probe.json
```

Each probe goes in a thread of its own, so a held request never delays the next one. With `--version` the probe stops
`--settle` seconds after `/v1/health` reports that version. Over both routes it counts:

- `5xx`: answers 500 to 599, from the api or from the proxy (502 and 503 while no api serves);
- `not_routed`: 404 from `/v1/health/live`, which a proxy answers while no container of the api is routed to;
- `connection_errors`: refused, reset or unresolved connections, and requests past `--timeout`;
- `lost_claims`: runs of `--run` that went to `lost`, or back to `queued` from a state a worker holds: a claim or a
  lease the deploy broke;
- `switch_seconds`: from the first request that failed or took more than `--slow` seconds to the end of the last one;
  `held_max_seconds` is the longest request, which a proxy that holds requests during the swap stretches.

It exits 0 whatever it measured, 2 on a wrong argument; the token is sent as a bearer and never printed.

Two commits can report the same version, so `--version` alone can pass while old pods still answer. Add
`--commit SHA` (the full SHA, or a prefix of at least 7 hex characters, matched against the full `commit` field of
`/v1/health`, which the image sets from `EVO_HUB_COMMIT`; case is ignored) and the new build counts as seen only when
a 200 answer reports `status: ok` and that commit as a full 40- or 64-digit hexadecimal SHA. With both flags,
the version must match too, and one `/v1/health` request per
probe serves both. `version_seen_s` is then the first such answer, and the report gains a `commit` object:

- `first_seen_s`: seconds from the start to that first answer, null if it never came;
- `other_before_seen` and `other_after_seen`: healthy answers from a different commit or version before and after
  the first match;
- `unknown`: missing, unhealthy or malformed answers, including an incomplete commit, never
  counted as healthy or as the new commit; `answers` is the total; `wanted` echoes the prefix;
- `last_other_commit`: the full SHA, lowercased, of the last answer that was 200, `status: ok`, carried a valid
  40- or 64-digit SHA and was not the wanted commit; null if none came. Errors, malformed SHAs, wanted matches and
  a matching SHA with another version never overwrite it. It says which build answered last, not whether it is older
  or newer than the wanted one.

The probe keeps counting until `--settle` seconds after the first sighting. Without `--commit` the output is the
same as before.

Measured on 2026-12-04 on one machine, with Traefik v3.6 and the route above, the hub image and an empty graph; each
switch stops the api and starts a new one under the same alias, while the probe runs through Traefik:

| Switch | Gap, stop to listening | Requests | 5xx | Connection errors | Longest hold |
|---|---|---|---|---|---|
| Normal start | 9.5 s | 140 | 0 | 0 | 9.5 s |
| Start 90 s slower (a long warm load, dependents that stop late) | 98.7 s | 400 | 0 | 0 | 98.2 s |
| The same route without the hold | 9.0 s | 120 | 18 | 2 | none |

Each api peaked at 293 to 314 MiB with an empty graph, one at a time. The RAM of a second api is estimated, not
measured: its base of about 0.3 GB plus the pages of the graph files it maps, which the kernel takes back under the
limit, and which `EVO_HUB_KG_WARM_BYTES` stops it warming past a resident size. Lost claims are covered by `tests/hub/test_run_stream.py`, not by
this measurement.

## Logs

The api, worker, worker-kg, deliver and plugins services write their log lines to stderr, which `docker logs` shows
until the container is recreated, and, with `EVO_HUB_LOG_DIR=/logs`, to files on a volume that outlives it. The
compose file mounts the volume `hub-logs` at `/logs` on the api, worker, worker-kg and deliver services, and the
plugins service writes to a volume of its own, `plugin-logs`, at `/logs/plugins`, which the api mounts read-only at
the same path: the plugins service runs third-party backends, so it never sees the other services' files. The image
owns the directories (`/logs/<service>` belongs to the hub's user, `/logs/plugins` to root with the hub's group), and
a new volume takes them over.

Each process writes a file of its own, `/logs/<service>/<host>-<pid>-<time>.log`, so the two `worker-kg` replicas and
an old and a new container never share one. A file ends at 64 MB or at the end of its UTC day. Each service keeps 14
days and at most 2 GiB of files, the oldest deleted first; `EVO_HUB_LOG_DAYS` and `EVO_HUB_LOG_MAX_BYTES` change
that. A full disk turns the files off for a few minutes and never stops a service.

A hub admin reads them without a shell on the host, masked as every log line is:

```sh
evo-agents hub admin logs --service api --since 2h --grep "status=500"
evo-agents hub admin logs --service worker-kg --since 7d --limit 5000 --json
```

`--since` goes back at most `14d`, the newest 1,000 lines print by default and 10,000 at most. Every read adds a
`logs.read` row to the audit trail.

## Two hubs on one machine

Each instance is a compose project of its own (`docker compose -p <name>`, or an app of its own on the platform),
with its own database, bucket and volumes. The services reach each other by aliases on the project's own network
(`evo-agents-hub-api`, `evo-agents-hub-plugins`), so two hubs on one Docker host never reach each other's api or
plugin host. The api also answers on the shared platform network by `EVO_HUB_API_ROUTE_ALIAS`, which the proxy's
route of `/v1` names (section Deploys that drop no request): give each hub on the host an alias of its own, and its
route that alias. To try a second hub beside a first with the local stack of `docs/hub.md` (section Running the stack
locally), give it another project name, other host ports, and a platform network of its own: `docker-compose.dev.yml`
gives that network the same name in every project, where both stacks' Postgres would answer to `postgres`.

```yaml
# docker-compose.second.yml
networks:
  platform:
    name: evo-agents-hub-second-platform
```

```sh
EVO_HUB_DEV_API_PORT=8180 EVO_HUB_DEV_WEB_PORT=3100 docker compose -p evo-agents-hub-second \
  -f deploy/hub/docker-compose.yml -f deploy/hub/docker-compose.dev.yml -f docker-compose.second.yml \
  --env-file second.env up -d --build
```

`second.env` is a copy of `deploy/hub/.env.example` with this hub's own admins, publishers, secrets and bucket name.
