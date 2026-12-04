"""Hub server configuration, read from ``EVO_HUB_*`` variables; a command line flag wins over its variable.

A missing required variable or a malformed value raises ``ConfigError`` naming the variable, and the command
stops before anything starts. Loading a configuration registers its secrets with ``log`` so no log line can
carry them. Standard library only.

Sign-in is optional configuration: without EVO_HUB_GITHUB_CLIENT_ID nobody can sign in, and without the client
secret, the session secret or the public URL the web sign-in answers 503 while the CLI's device flow still works.
The GitHub URLs are configurable so tests and Playwright can point the hub at a fake GitHub.

The blob store (Cloudflare R2, or any S3 API) is configured by the four EVO_HUB_S3_* variables together: none of
them leaves it unconfigured, so the blob routes answer 503 and ``hub worker`` refuses to start; some but not all of
them is a ConfigError naming the first one missing. The key pair is registered as secrets like the DSN password.
EVO_HUB_S3_INTERNAL_ENDPOINT, optional, is where the api and the worker reach the same store themselves, such as the
store's address on the platform's network when EVO_HUB_S3_ENDPOINT is a public hostname behind a proxy that caps a
request's body; the presigned URLs handed to clients keep EVO_HUB_S3_ENDPOINT. Set without the four, it is a
ConfigError.
EVO_HUB_S3_PROVIDER names the service behind that S3 API, one of S3_PROVIDERS (``r2`` when unset), and so the region
the requests are signed for and the addressing style of their URLs. EVO_HUB_S3_REGION and EVO_HUB_S3_ADDRESSING_STYLE
(``path`` or ``virtual``) override the provider's; a provider whose region has no default (``aws``, ``b2``) reads it
from the endpoint's host name, and without one there it is a ConfigError naming EVO_HUB_S3_REGION. The three are
ConfigErrors too when set without the four.
EVO_HUB_BLOB_CONCURRENCY caps the uploads one process checks and copies in the store at once, every commit together
(``evo_agents.hub.blobs.core``). EVO_HUB_KG_KEEP_ARTIFACTS is how many of each project's newest built graphs keep their
artifact in the bucket (``evo_agents.hub.kg.build.prune``); at least 1, since the api reads the newest.
EVO_HUB_KG_UPLOAD_MAX_BYTES is the largest archive a writer may upload as a source of a project's graph (``hub kg
upload``, ``evo_agents.hub.server.kg.routes.uploads``): 20 GiB by default, at most MAX_KG_UPLOAD_MAX_BYTES, which the parts of
one multipart upload can carry.
EVO_HUB_KG_SNAPSHOT_DIR is a directory where the process serving the knowledge graph keeps each project's graph it holds
in memory as a file (``evo_agents.hub.kg.serve.cache``), read back at its next start instead of every row; unset, none
is kept. A cache: deleting it is safe, the next start reads the tables.
EVO_HUB_KG_WARM_BYTES is the resident memory in bytes past which the warm after a start loads no more graphs
(``evo_agents.hub.kg.serve.snapshots``); unset, only the share of the memory limit counts. deploy/hub/rollout.sh sets it
on a new api that starts beside the old one on a host short of the memory of two.
EVO_HUB_KG_SERVE_URL is where the api forwards the kg_* calls (``hub kg-serve``,
``evo_agents.hub.server.kg.routes.serving``), with EVO_HUB_KG_SERVE_SECRET (MIN_KG_SERVE_SECRET characters at least),
which both processes share; the URL without the secret is a ConfigError. Unset, the api answers them itself.
EVO_HUB_RUN_LOG_DAYS is how many days the events of a finished run are kept before the daily hub.prune_run_events
deletes them (``evo_agents.hub.server.runs.service.state``). EVO_HUB_AUDIT_DAYS is how many days an audit row is kept before
the daily hub.prune_audit deletes it (``evo_agents.hub.worker``): 365 by default, from 30 to 3650, so a month of the
trail always stays. EVO_HUB_TRANSCRIPT_DAYS is how many days the hub keeps a session's transcript after its last part
came before the daily hub.prune_transcripts deletes its content (``evo_agents.hub.server.runs.routes.transcripts``): 365 by
default, from 30 to 3650. EVO_HUB_SIGNAL_DAYS is how many days the hub keeps a signal after it was measured before
the daily hub.prune_signals deletes it (``evo_agents.hub.signals``): 400 by default, from 30 to 3650.
EVO_HUB_WORKER_SAMPLE_DAYS is how many days the hub keeps the samples of machines before the daily
hub.prune_machine_samples deletes them (``evo_agents.hub.machine_samples``): 7 by default, from 1 to 90.
EVO_HUB_RUN_LEASE_SECONDS is how long a claim and each heartbeat lease a run for (``runs.LEASE_SECONDS`` by default);
the reaper finds a run lost once its lease ran out, so tests shorten it, and it must stay well above the daemon's
heartbeat of 15 seconds. EVO_HUB_DECISION_WAIT_SECONDS is how long a run waits
for its owner's answer, holding its worker's slot, before the reaper (the job hub.recover_runs of ``hub worker``) parks
it (``runs.DECISION_WAIT_SECONDS``, 10 minutes, by default); the end-to-end tests shorten it to see a run parked and
resumed.
EVO_HUB_WEB_TIME_ZONE, the time zone of the dates the web renders (Asia/Ho_Chi_Minh by default), is also the time
zone of a member's quiet hours and summary push until they choose one (``evo_agents.hub.server.push.service.tiers``): an
IANA name such as Asia/Tokyo.

deploy/hub/docker-compose.yml passes the api and the worker every variable read here except those the image sets
(EVO_HUB_HOST, EVO_HUB_PORT, EVO_HUB_DATA_DIR) and those only tests point elsewhere (the GitHub and Telegram URLs and
EVO_HUB_GITHUB_TIMEOUT); tests/hub/test_compose.py fails, naming the lines to add, when a new one is missing there or
in deploy/hub/.env.example.

EVO_HUB_FORWARDED_ALLOW_IPS lists the addresses or networks of the reverse proxies whose X-Forwarded-For uvicorn
believes, comma-separated, or ``*``; the client address it yields keys the limit on refused pairing codes. Unset, it
keeps uvicorn's own default (its FORWARDED_ALLOW_IPS variable, else the loopback addresses), so nothing new is
trusted. The session secret also keys the hashes of pairing codes, which therefore need it, and the split of the
Curator's replay suites (``evo_agents.hub.curator.replay.split_of``), which no hub builds without it.

Credentials of runs (``docs/credentials.md``) are optional configuration too. EVO_HUB_SECRETS_KEY is the AES-256-GCM
key that seals them (``evo_agents.hub.server.credentials.models.sealing``), 32 bytes in base64url: without it a route that writes a
secret answers 503 and a run asking for its leases gets none, with the reason. EVO_HUB_GITHUB_APP_ID (the App's ID
or client ID) and EVO_HUB_GITHUB_APP_PRIVATE_KEY (its PEM, where ``\\n`` may stand for each line break, as one line
of an environment file needs) go together or not at all: without them a run gets no GitHub token. The key and the
PEM, its lines included, are registered as secrets, and no error names their value. EVO_HUB_CURATOR_APP_ID and
EVO_HUB_CURATOR_APP_PRIVATE_KEY are the second App, evo-agents-curator, read the same way: the runs of the Curator get
their tokens from it alone (``evo_agents.hub.curator.judge``), and without it they get none, while every other run keeps the
first App's.

The Telegram channel (the core plugin telegram of evo-agents-core-plugins) is optional too. EVO_HUB_TELEGRAM_BOT_TOKEN
is the token of the hub's one bot, as BotFather gives it, and EVO_HUB_TELEGRAM_WEBHOOK_SECRET the secret_token the hub
sets with setWebhook and checks on every update (1 to 256 characters of A-Z, a-z, 0-9, _ and -). Both are registered as
secrets. Without either the channel is off: linking answers 503, the webhook 404, a delivery to Telegram fails at once,
and the hub runs on. EVO_HUB_TELEGRAM_API_URL is where the Bot API is (https://api.telegram.org), so tests can point the
hub at a fake one.

Web Push (``evo_agents.hub.server.push.webpush``) is optional too. EVO_HUB_VAPID_PRIVATE_KEY is the hub's VAPID key, the
private scalar of a P-256 key in base64url (32 bytes, 43 characters), registered as a secret; the public key browsers
subscribe with is derived from it. EVO_HUB_VAPID_SUBJECT is where a push service may reach the hub's operator, a
mailto: or https: URL, EVO_HUB_PUBLIC_URL when unset. Without the key, or without a subject and a public URL, Web Push
is off: GET /v1/push/config says so, a delivery to a browser fails at once, and the rest of the outbox runs as before.
Pushes to the hub's apps (``evo_agents.hub.server.push.service.native``) are optional the same way, each sender on its
own. APNs takes EVO_HUB_APNS_KEY_ID and EVO_HUB_APNS_TEAM_ID (10 characters of A-Z and 0-9 each, as Apple shows them)
and EVO_HUB_APNS_PRIVATE_KEY, the .p8 file of that key (a P-256 key in PEM, where ``\\n`` may stand for each line
break), registered as a secret; a device names its app's topic and its environment itself. FCM takes
EVO_HUB_FCM_SERVICE_ACCOUNT, the JSON key file of a Google service account that may send Firebase Cloud Messaging, on
one line or in base64, registered as a secret with its private key. Without all of a sender's variables that sender
is off, as Web Push is without its key; a malformed one is a ConfigError naming it, never showing it.

Plugins (``evo_agents.plugins``) are optional too. EVO_HUB_PLUGIN_PUBLISHERS lists the publishers whose signed bundles
the hub accepts, comma-separated ``ID=sigstore:OWNER/REPO/.github/workflows/FILE.yml`` (a GitHub Actions workflow that
signs keyless with Sigstore) or ``ID=ed25519:KEY`` (a public key, 32 bytes in base64) entries, several for one id when
it has several workflows or keys (``evo_agents.plugins.signing.parse_publishers``). Unset, the hub trusts nobody and
refuses every bundle. EVO_HUB_PLUGIN_CORE_PUBLISHERS lists, comma-separated, the ids among them whose plugins may be
core plugins, with Python in the hub's processes; each must be in EVO_HUB_PLUGIN_PUBLISHERS. A hub admin may trust
more publishers from the web or the CLI as they install from a market (``plugin_publishers``, docs/market.md), unless
EVO_HUB_PLUGIN_PUBLISHERS_LOCKED is true. EVO_HUB_MARKET_DEFAULT_SOURCE is the GitHub repo OWNER/REPO of the market the
hub lists unless its admins remove it, maycuatroi1/evo-agents-market when unset, none when set to
``none`` or empty.

A hub sells paid plugins when a hub admin turns its feature seller on (docs/market.md, section Selling plugins).
EVO_HUB_SELLER_ID is its id in the markets that list it (``sellers[].id`` of their index), EVO_HUB_SELLER_KEY the
Ed25519 key that signs its licences, the 32-byte seed in base64 that ``evo-agents hub market seller-key`` writes,
registered as a secret and never printed. EVO_HUB_SELLER_PAYMENT_INSTRUCTIONS is what a buyer is told to pay by (the
seller's bank account), and EVO_HUB_SELLER_SIGNAL_PROJECT the project the hub writes its signals
market.active_licenses and market.revenue_usd_month into, none when unset.

The backends of isolated plugins run in the plugin host, ``evo-agents hub plugin-host``, a service of its own that
holds none of the hub's variables (docs/plugins.md). EVO_HUB_PLUGIN_HOST_URL is where the api reaches it (on the
compose network, http://evo-agents-hub-plugins:8090) and EVO_HUB_PLUGIN_HOST_TOKEN the secret the two share, at least
32 characters and not the value an example once showed, registered as a secret: the host sends it to the api's
/internal/plugin-host/ routes, which the reverse proxy does not forward, and the api to the host. Without both the api
runs no backend: those routes answer 503, and so does a call to a plugin.

The model gateway (OmniRoute, ``evo_agents.hub.server.gateway.client.omniroute``) is optional too. EVO_HUB_GATEWAY_SECRET, at
least 32 characters and registered as a secret, is the one root secret the api and the gateway's service share: the
gateway derives its own secrets and its dashboard password from it, and the api derives the same password to manage
it. EVO_HUB_GATEWAY_URL is where the api reaches it, http://evo-agents-hub-gateway:20128 on the compose network by
default. Without the secret the gateway is off: the hub runs as before, and whatever needs the gateway says it is not
configured.

The event bus is optional as well (``evo_agents.hub.bus``). EVO_HUB_BROKER_URL, an amqp:// or amqps:// URL of a
RabbitMQ whose password is registered as a secret, turns it on: what a commit stores for plugins and notification
channels goes out through the broker and ``evo-agents hub deliver`` within seconds. Without it nothing connects to a
broker and the hub delivers through its jobs, as before.

So is Redis (``evo_agents.hub.cache``). EVO_HUB_REDIS_URL, a redis://, rediss:// or unix:// URL whose password is
registered as a secret, makes the hub's cache and its rate limits shared by its processes. Without it each process
keeps both in its memory.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from evo_agents.hub.config import sections
from evo_agents.hub.config.env import ConfigError
from evo_agents.hub.config.env import number as _number
from evo_agents.hub.config.env import secret as _secret
from evo_agents.hub.config.env import text as _text
from evo_agents.hub.config.env import url as _url
from evo_agents.hub.config.sections import (
    APNS_VARIABLES,
    CURATOR_APP_VARIABLES,
    FCM_VARIABLE,
    GATEWAY_VARIABLES,
    GITHUB_APP_VARIABLES,
    PLUGIN_HOST_VARIABLES,
    S3_VARIABLES,
    TELEGRAM_VARIABLES,
    VAPID_VARIABLES,
)
from evo_agents.hub.curator.core import MAX_TIME_ZONE_CHARS, TIME_ZONE
from evo_agents.hub.log import dsn_password, register_secret
from evo_agents.hub.runs.core import DECISION_WAIT_SECONDS, LEASE_SECONDS
from evo_agents.plugins.host import MIN_HOST_TOKEN, host_token_problem
from evo_agents.plugins.market import DEFAULT_SOURCE as DEFAULT_MARKET
from evo_agents.plugins.market import REPO as MARKET_REPO
from evo_agents.plugins.signing import PUBLISHER_ID, Publisher, parse_publishers

# The blob store's bound (evo_agents.hub.blobs.core takes it from here: that module needs boto3, this one only the stdlib).
DEFAULT_BLOB_CONCURRENCY = 32
MAX_BLOB_CONCURRENCY = 256
# The retention of built graphs (evo_agents.hub.kg.build.prune): the artifacts of each project's newest graphs that stay.
DEFAULT_KG_KEEP_ARTIFACTS = 3
MAX_KG_KEEP_ARTIFACTS = 1000
DEFAULT_KG_UPLOAD_MAX_BYTES = 20 * 1024**3
MAX_KG_UPLOAD_MAX_BYTES = 600 * 1024**3  # 10,000 parts of 64 MiB, the most one multipart upload has (kg_uploads)
# Days the events of a finished run stay (evo_agents.hub.server.runs.service.reaper.prune_run_events).
DEFAULT_RUN_LOG_DAYS = 30
MAX_RUN_LOG_DAYS = 3650
# Days an audit row stays (evo_agents.hub.worker.prune_audit).
DEFAULT_AUDIT_DAYS = 365
MIN_AUDIT_DAYS = 30
MAX_AUDIT_DAYS = 3650
# Days a session's transcript stays after its last part came (evo_agents.hub.server.runs.routes.transcripts.prune_transcripts).
DEFAULT_TRANSCRIPT_DAYS = 365
MIN_TRANSCRIPT_DAYS = 30
MAX_TRANSCRIPT_DAYS = 3650
# Days a signal stays after it was measured (evo_agents.hub.signals.prune_signals).
DEFAULT_SIGNAL_DAYS = 400
MIN_SIGNAL_DAYS = 30
MAX_SIGNAL_DAYS = 3650
# Days a sample of a machine stays (evo_agents.hub.machine_samples.prune).
DEFAULT_WORKER_SAMPLE_DAYS = 7
MAX_WORKER_SAMPLE_DAYS = 90
# Seconds a claim and each heartbeat lease a run for (evo_agents.hub.server.runs).
MIN_RUN_LEASE_SECONDS = 5
MAX_RUN_LEASE_SECONDS = 3600
# Seconds a run waits for its owner's answer before the reaper parks it (evo_agents.hub.server.runs.service.state).
MIN_DECISION_WAIT_SECONDS = 1
MAX_DECISION_WAIT_SECONDS = 7 * 86400
# The time zone of the web's dates and of members' notification settings until they choose one (web/src/i18n).
DEFAULT_WEB_TIME_ZONE = "Asia/Ho_Chi_Minh"

DEFAULT_DATA_DIR = "~/.evo/hub-server/cache"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
DEFAULT_GITHUB_URL = "https://github.com"
DEFAULT_GITHUB_API_URL = "https://api.github.com"
DEFAULT_GITHUB_TIMEOUT = 10.0  # seconds for one call to GitHub, connecting included
MIN_SESSION_SECRET = 32  # characters; the secret keys HMAC-SHA256
MIN_PLUGIN_HOST_TOKEN = MIN_HOST_TOKEN  # characters of the secret the api and the plugin host share
DEFAULT_GATEWAY_URL = "http://evo-agents-hub-gateway:20128"  # the gateway's alias on its compose network
MIN_KG_SERVE_SECRET = 32  # characters of the secret the api and kg-serve share
MIN_GATEWAY_SECRET = 32  # characters of the root secret the api and the gateway share
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")  # a GitHub login, as the users table accepts it
S3_INTERNAL_ENDPOINT = "EVO_HUB_S3_INTERNAL_ENDPOINT"  # optional: where the hub itself reaches the store
S3_PROVIDER = "EVO_HUB_S3_PROVIDER"  # optional: the service behind the S3 API, r2 when unset
S3_REGION = "EVO_HUB_S3_REGION"  # optional: the region requests are signed for, the provider's when unset
S3_ADDRESSING_STYLE = "EVO_HUB_S3_ADDRESSING_STYLE"  # optional: path or virtual, the provider's when unset
S3_OPTIONAL = (S3_PROVIDER, S3_REGION, S3_ADDRESSING_STYLE)
ADDRESSING_STYLES = ("path", "virtual")
S3_REGION_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")  # an S3 bucket name, as R2 accepts it


@dataclass(frozen=True)
class S3Provider:
    """What the hub needs to know of a service behind an S3 API. ``region`` None: the region is the bucket's own,
    read from the endpoint's host name by ``region_in_host`` (its group ``region``) when EVO_HUB_S3_REGION is unset.
    ``batch_delete`` False: the service has no DeleteObjects, so keys are deleted one call each."""

    region: str | None
    addressing_style: str = "path"
    batch_delete: bool = True
    region_in_host: re.Pattern | None = None


S3_PROVIDERS = {
    # Cloudflare R2: https://<account id>.r2.cloudflarestorage.com, region "auto" as Cloudflare documents.
    "r2": S3Provider("auto"),
    # Amazon S3: https://s3.<region>.amazonaws.com; buckets are reached by host name, as AWS recommends.
    "aws": S3Provider(
        None, "virtual", region_in_host=re.compile(r"s3[.-](?:dualstack\.)?(?P<region>[a-z0-9-]+)\.amazonaws\.com")
    ),
    # Google Cloud Storage's XML API with HMAC keys: https://storage.googleapis.com; it has no DeleteObjects.
    "gcs": S3Provider("auto", batch_delete=False),
    # Backblaze B2: https://s3.<region>.backblazeb2.com.
    "b2": S3Provider(None, region_in_host=re.compile(r"s3\.(?P<region>[a-z0-9-]+)\.backblazeb2\.com")),
    # Self-hosted stores, which take any region and serve every bucket under one host.
    "minio": S3Provider("us-east-1"),
    "seaweedfs": S3Provider("us-east-1"),
    "other": S3Provider("us-east-1"),  # any other S3 API; EVO_HUB_S3_REGION and _ADDRESSING_STYLE adjust it
}
DEFAULT_S3_PROVIDER = "r2"
# The HubConfig fields of the blob store, which evo_agents.hub.blobs.core.BlobStore.from_settings takes.
BLOB_STORE_FIELDS = (
    "s3_endpoint",
    "s3_bucket",
    "s3_access_key_id",
    "s3_secret_access_key",
    "s3_internal_endpoint",
    "s3_provider",
    "s3_region",
    "s3_addressing_style",
)
SECRETS_KEY_BYTES = 32  # the AES-256-GCM key of evo_agents.hub.server.credentials.models.sealing
SELLER_KEY_BYTES = 32  # the seed of an Ed25519 key
SELLER_PROJECT = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")  # evo_agents.hub.server.base.models.PROJECT_NAME
SECRETS_KEY = re.compile(r"[A-Za-z0-9_-]{43}=?")  # 32 bytes in base64url, padded or not
GITHUB_APP_ID = re.compile(r"[0-9]{1,20}|Iv[0-9A-Za-z.]{1,40}")  # the App's ID, or its client ID; JWT's iss takes both
DEFAULT_TELEGRAM_API_URL = "https://api.telegram.org"
TELEGRAM_BOT_TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,100}")  # <bot id>:<secret>, as BotFather gives it
TELEGRAM_WEBHOOK_SECRET = re.compile(r"[A-Za-z0-9_-]{1,256}")  # what setWebhook takes as secret_token
VAPID_KEY = re.compile(r"[A-Za-z0-9_-]{43}=?")  # the private scalar of a P-256 key: 32 bytes in base64url
# The order of P-256's group: a private scalar lies in [1, n - 1] (SEC 2, section 2.4.2).
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
VAPID_SUBJECT = re.compile(r"mailto:[^\s@]+@[^\s@]+|https://[^\s]+")  # what RFC 8292's "sub" may be
APPLE_ID = re.compile(r"[A-Z0-9]{10}")  # a key ID or a team ID, as the Apple Developer account shows it
# The DER of an elliptic-curve key on P-256 names both: id-ecPublicKey and prime256v1 (RFC 5480, section 2.1.1).
EC_KEY_OID, P256_OID = bytes.fromhex("06072a8648ce3d0201"), bytes.fromhex("06082a8648ce3d030107")
RSA_KEY_OID = bytes.fromhex("06092a864886f70d010101")  # rsaEncryption (RFC 8017, appendix C)
GOOGLE_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
SERVICE_ACCOUNT_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
# The PEM GitHub gives an App (PKCS#1), or the same key as PKCS#8; the second group is its base64.
PRIVATE_KEY_PEM = re.compile(
    r"-----BEGIN ((?:RSA )?)PRIVATE KEY-----\n([A-Za-z0-9+/=\n]+)\n-----END \1PRIVATE KEY-----"
)


@dataclass(frozen=True)
class HubConfig:
    dsn: str
    data_dir: Path  # a cache: everything in it can be rebuilt from Postgres and the blob store
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    sentry_dsn: str | None = None
    pool_min_size: int = 1
    pool_max_size: int = 10
    pool_timeout: float = 10.0  # seconds to wait for a pooled connection before failing the request
    heartbeat_pool_size: int = 3  # connections of the api's own pool for the workers' heartbeats and claims (``db``)
    admins: frozenset[str] = frozenset()  # lowercased GitHub logins from EVO_HUB_ADMINS
    github_client_id: str | None = None  # public: the CLI asks for it to start the device flow
    github_client_secret: str | None = None  # the web flow's code exchange; never logged or returned
    session_secret: str | None = None  # signs the web login cookie, keys the CSRF tokens and the pairing code hashes
    public_url: str | None = None  # where browsers reach the hub, without a trailing slash
    github_url: str = DEFAULT_GITHUB_URL
    github_api_url: str = DEFAULT_GITHUB_API_URL
    github_timeout: float = DEFAULT_GITHUB_TIMEOUT
    s3_endpoint: str | None = None  # the account's S3 API, https://<account id>.r2.cloudflarestorage.com for R2
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None  # never logged
    s3_secret_access_key: str | None = None  # never logged or returned
    s3_internal_endpoint: str | None = None  # where the api and worker call the store; None: s3_endpoint
    s3_provider: str = DEFAULT_S3_PROVIDER  # a key of S3_PROVIDERS
    s3_region: str = "auto"  # the region requests are signed for
    s3_addressing_style: str = "path"  # path: <endpoint>/<bucket>/<key>; virtual: <bucket>.<endpoint host>/<key>
    blob_concurrency: int = DEFAULT_BLOB_CONCURRENCY  # uploads one process seals or publishes at once
    kg_keep_artifacts: int = DEFAULT_KG_KEEP_ARTIFACTS  # newest graphs per project whose artifact the retention keeps
    kg_upload_max_bytes: int = DEFAULT_KG_UPLOAD_MAX_BYTES  # the largest archive `hub kg upload` takes
    kg_snapshot_dir: Path | None = None  # where each graph held in memory is kept as a file too; None: nowhere
    kg_warm_bytes: int | None = None  # resident bytes past which the warm after a start loads nothing more
    kg_serve_url: str | None = (
        None  # where the api forwards kg_* calls (``hub kg-serve``); None: it answers them itself
    )
    kg_serve_secret: str | None = None  # what the api and kg-serve share; never logged or returned
    run_log_days: int = DEFAULT_RUN_LOG_DAYS  # days a finished run's events are kept
    audit_days: int = DEFAULT_AUDIT_DAYS  # days an audit row is kept
    transcript_days: int = DEFAULT_TRANSCRIPT_DAYS  # days a transcript is kept after its last part came
    signal_days: int = DEFAULT_SIGNAL_DAYS  # days a signal is kept after it was measured
    worker_sample_days: int = DEFAULT_WORKER_SAMPLE_DAYS  # days a sample of a machine is kept
    run_lease_seconds: int = LEASE_SECONDS  # how long a claim and each heartbeat lease a run for
    decision_wait_seconds: int = DECISION_WAIT_SECONDS  # how long a plan run waits for an answer before it parks
    web_time_zone: str = DEFAULT_WEB_TIME_ZONE  # an IANA name: members' notification settings until they choose one
    forwarded_allow_ips: str | None = None  # proxies whose X-Forwarded-For uvicorn believes; None: uvicorn's default
    secrets_key: bytes | None = None  # seals the credentials of runs; never logged, returned or stored
    github_app_id: str | None = None  # the GitHub App that makes the runs' tokens: its ID or client ID
    github_app_private_key: str | None = None  # its PEM, with real line breaks; never logged or returned
    curator_app_id: str | None = None  # the Curator's App, evo-agents-curator: its runs' tokens come from it alone
    curator_app_private_key: str | None = None  # its PEM, with real line breaks; never logged or returned
    telegram_bot_token: str | None = None  # the hub's bot; never logged, returned or stored
    telegram_webhook_secret: str | None = None  # the secret_token of its webhook; never logged or returned
    telegram_api_url: str = DEFAULT_TELEGRAM_API_URL
    vapid_private_key: str | None = None  # the hub's VAPID key in base64url; never logged or returned
    vapid_subject: str | None = None  # where push services may reach the operator; None: the public URL
    apns_key_id: str | None = None  # the APNs key the hub signs its provider tokens with
    apns_team_id: str | None = None  # the Apple Developer team that key belongs to
    apns_private_key: str | None = None  # that key's .p8, PEM with real line breaks; never logged or returned
    fcm_project_id: str | None = None  # the Firebase project of the hub's service account
    fcm_client_email: str | None = None  # the service account
    fcm_private_key: str | None = None  # its private key, PEM; never logged or returned
    plugin_publishers: tuple[Publisher, ...] = ()  # whose signed plugin bundles the hub accepts
    plugin_core_publishers: frozenset[str] = frozenset()  # the ids among them whose plugins may be core plugins
    plugin_publishers_locked: bool = False  # hub admins may not trust more publishers than the operator lists
    market_default_source: str | None = None  # OWNER/REPO of the market the hub adds on its first refresh
    plugin_host_url: str | None = None  # where the api reaches the plugin host
    plugin_host_token: str | None = None  # the secret the api and the plugin host share; never logged or returned
    gateway_url: str | None = None  # where the api reaches the model gateway; None while it is off
    seller_id: str | None = None  # the hub's id as a seller in the markets' indexes
    seller_key: bytes | None = None  # the seed of the Ed25519 key that signs its licences; never logged or returned
    seller_payment_instructions: str | None = None  # how a buyer pays an order
    seller_signal_project: str | None = None  # the project of the signals of its sales
    gateway_secret: str | None = None  # the root secret the api and the gateway share; never logged or returned
    broker_url: str | None = None  # the event bus's RabbitMQ, None while it is off; holds a password, never logged
    redis_url: str | None = None  # the shared cache's Redis, None while each process keeps its own; never logged

    def __repr__(self) -> str:  # the DSNs and secrets are credentials; keep them out of tracebacks and debug output
        return f"HubConfig(data_dir={str(self.data_dir)!r}, host={self.host!r}, port={self.port})"

    def is_admin(self, login: str | None) -> bool:
        """Whether ``login`` is listed; pass the login an account answers to as an admin (``security.admin_login``),
        never the GitHub login it signed in with, which another account can take."""
        return login is not None and login.lower() in self.admins

    # The named sections of this configuration (``evo_agents.hub.config.sections``), each read off its fields.
    database = sections.Part(sections.Database)
    server = sections.Part(sections.Server)
    web_login = sections.Part(sections.WebLogin)
    blob_store = sections.Part(sections.BlobStoreSection)
    knowledge_graph = sections.Part(sections.KnowledgeGraph)
    retention = sections.Part(sections.Retention)
    runs = sections.Part(sections.Runs)
    credentials = sections.Part(sections.Credentials)
    github_apps = sections.Part(sections.GitHubApps)
    telegram = sections.Part(sections.Telegram)
    push = sections.Part(sections.Push)
    plugins = sections.Part(sections.Plugins)
    gateway = sections.Part(sections.Gateway)
    seller = sections.Part(sections.Seller)
    bus = sections.Part(sections.Bus)

    def web_login_missing(self) -> list[str]:
        """The variables the web sign-in still needs; empty when it can run."""
        return self.web_login.missing()

    def blob_store_missing(self) -> list[str]:
        """The EVO_HUB_S3_* variables the blob store still needs; empty when it is configured."""
        return self.blob_store.missing()

    def credentials_missing(self) -> list[str]:
        """The variable the hub needs to keep secrets and lease credentials; empty when it can."""
        return self.credentials.missing()

    def plugin_host_missing(self) -> list[str]:
        """The EVO_HUB_PLUGIN_HOST_* variables the backends of isolated plugins still need; empty when they run."""
        return self.plugins.missing()

    def gateway_missing(self) -> list[str]:
        """The variable the model gateway still needs; empty when it is on."""
        return self.gateway.missing()

    def telegram_missing(self) -> list[str]:
        """The EVO_HUB_TELEGRAM_* variables the Telegram channel still needs; empty when it is on."""
        return self.telegram.missing()

    @property
    def push_subject(self) -> str | None:
        """The subject of the hub's VAPID JWTs: EVO_HUB_VAPID_SUBJECT, else the public URL."""
        return self.vapid_subject or self.public_url

    def webpush_missing(self) -> list[str]:
        """The variables Web Push still needs, the key and a subject (or the public URL); empty when it is on."""
        return self.push.webpush_missing(self.push_subject)

    def apns_missing(self) -> list[str]:
        """The EVO_HUB_APNS_* variables APNs still needs; empty when the hub sends to iPhones."""
        return self.push.apns_missing()

    def fcm_missing(self) -> list[str]:
        """The variable FCM still needs; empty when the hub sends to Android phones."""
        return self.push.fcm_missing()

    def github_app_missing(self) -> list[str]:
        """The EVO_HUB_GITHUB_APP_* variables the runs' GitHub tokens still need; empty when the App is configured."""
        return self.github_apps.missing()

    def curator_app_missing(self) -> list[str]:
        """The EVO_HUB_CURATOR_APP_* variables the Curator's runs still need; empty when its App is configured."""
        return self.github_apps.curator_missing()


def _blob_concurrency(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_BLOB_CONCURRENCY"
    value = _number(env, name, DEFAULT_BLOB_CONCURRENCY, minimum=1)
    if value > MAX_BLOB_CONCURRENCY:
        raise ConfigError(name, f"{name} must be at most {MAX_BLOB_CONCURRENCY}, got {value}")
    return value


def _kg_upload_max_bytes(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_KG_UPLOAD_MAX_BYTES"
    value = _number(env, name, DEFAULT_KG_UPLOAD_MAX_BYTES, minimum=1)
    if value > MAX_KG_UPLOAD_MAX_BYTES:
        raise ConfigError(name, f"{name} must be at most {MAX_KG_UPLOAD_MAX_BYTES}, got {value}")
    return value


def _kg_serve(env: Mapping[str, str]) -> dict:
    """Where the api forwards kg_* calls and the secret it gives kg-serve; ``hub kg-serve`` reads the secret alone."""
    secret = _secret(env, "EVO_HUB_KG_SERVE_SECRET", MIN_KG_SERVE_SECRET)
    url = _url(env, "EVO_HUB_KG_SERVE_URL", None)
    if url is not None and secret is None:
        raise ConfigError("EVO_HUB_KG_SERVE_SECRET", "EVO_HUB_KG_SERVE_URL needs EVO_HUB_KG_SERVE_SECRET")
    return {"kg_serve_url": url, "kg_serve_secret": secret}


def _path(env: Mapping[str, str], name: str) -> Path | None:
    text = _text(env, name)
    return Path(text).expanduser() if text else None


def _kg_keep_artifacts(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_KG_KEEP_ARTIFACTS"
    value = _number(env, name, DEFAULT_KG_KEEP_ARTIFACTS, minimum=1)
    if value > MAX_KG_KEEP_ARTIFACTS:
        raise ConfigError(name, f"{name} must be at most {MAX_KG_KEEP_ARTIFACTS}, got {value}")
    return value


def _run_log_days(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_RUN_LOG_DAYS"
    value = _number(env, name, DEFAULT_RUN_LOG_DAYS, minimum=1)
    if value > MAX_RUN_LOG_DAYS:
        raise ConfigError(name, f"{name} must be at most {MAX_RUN_LOG_DAYS}, got {value}")
    return value


def _audit_days(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_AUDIT_DAYS"
    value = _number(env, name, DEFAULT_AUDIT_DAYS, minimum=MIN_AUDIT_DAYS)
    if value > MAX_AUDIT_DAYS:
        raise ConfigError(name, f"{name} must be at most {MAX_AUDIT_DAYS}, got {value}")
    return value


def _transcript_days(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_TRANSCRIPT_DAYS"
    value = _number(env, name, DEFAULT_TRANSCRIPT_DAYS, minimum=MIN_TRANSCRIPT_DAYS)
    if value > MAX_TRANSCRIPT_DAYS:
        raise ConfigError(name, f"{name} must be at most {MAX_TRANSCRIPT_DAYS}, got {value}")
    return value


def _signal_days(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_SIGNAL_DAYS"
    value = _number(env, name, DEFAULT_SIGNAL_DAYS, minimum=MIN_SIGNAL_DAYS)
    if value > MAX_SIGNAL_DAYS:
        raise ConfigError(name, f"{name} must be at most {MAX_SIGNAL_DAYS}, got {value}")
    return value


def _worker_sample_days(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_WORKER_SAMPLE_DAYS"
    value = _number(env, name, DEFAULT_WORKER_SAMPLE_DAYS, minimum=1)
    if value > MAX_WORKER_SAMPLE_DAYS:
        raise ConfigError(name, f"{name} must be at most {MAX_WORKER_SAMPLE_DAYS}, got {value}")
    return value


def _run_lease_seconds(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_RUN_LEASE_SECONDS"
    value = _number(env, name, LEASE_SECONDS, minimum=MIN_RUN_LEASE_SECONDS)
    if value > MAX_RUN_LEASE_SECONDS:
        raise ConfigError(name, f"{name} must be at most {MAX_RUN_LEASE_SECONDS}, got {value}")
    return value


def _decision_wait_seconds(env: Mapping[str, str]) -> int:
    name = "EVO_HUB_DECISION_WAIT_SECONDS"
    value = _number(env, name, DECISION_WAIT_SECONDS, minimum=MIN_DECISION_WAIT_SECONDS)
    if value > MAX_DECISION_WAIT_SECONDS:
        raise ConfigError(name, f"{name} must be at most {MAX_DECISION_WAIT_SECONDS}, got {value}")
    return value


def _web_time_zone(env: Mapping[str, str]) -> str:
    name = "EVO_HUB_WEB_TIME_ZONE"
    value = _text(env, name) or DEFAULT_WEB_TIME_ZONE
    if len(value) > MAX_TIME_ZONE_CHARS or not re.fullmatch(TIME_ZONE, value):
        raise ConfigError(name, f"{name} must be an IANA time zone such as Asia/Tokyo, got {value!r}")
    return value


def _forwarded_allow_ips(env: Mapping[str, str]) -> str | None:
    """EVO_HUB_FORWARDED_ALLOW_IPS as uvicorn takes it: ``*``, or IP addresses and networks, comma-separated. uvicorn
    reads anything else as a literal that never matches a TCP peer, so a typo would trust nobody without a word."""
    name = "EVO_HUB_FORWARDED_ALLOW_IPS"
    raw = _text(env, name)
    if raw is None:
        return None
    expected = f"{name} must be *, or IP addresses and networks such as 10.0.0.0/8, comma-separated"
    entries = [part.strip() for part in raw.split(",") if part.strip()]
    if not entries:
        raise ConfigError(name, expected)
    if entries == ["*"]:
        return "*"
    for entry in entries:
        parse = ipaddress.ip_network if "/" in entry else ipaddress.ip_address  # as uvicorn tells them apart
        try:
            parse(entry)
        except ValueError:
            raise ConfigError(name, f"{expected}, got {entry!r}") from None
    return ",".join(entries)


def _admins(env: Mapping[str, str]) -> frozenset[str]:
    logins = [part.strip() for part in (_text(env, "EVO_HUB_ADMINS") or "").split(",") if part.strip()]
    for login in logins:
        if not LOGIN.fullmatch(login):
            raise ConfigError("EVO_HUB_ADMINS", f"EVO_HUB_ADMINS must list GitHub logins, got {login!r}")
    return frozenset(login.lower() for login in logins)


def _blob_store(env: Mapping[str, str]) -> dict:
    """The S3 settings, all four or none, and the optional internal endpoint; the key pair is registered as secrets
    before anything can fail."""
    endpoint_name, bucket_name, key_name, secret_name = S3_VARIABLES
    key_id, secret = _secret(env, key_name), _secret(env, secret_name)
    values = {
        "s3_endpoint": _url(env, endpoint_name, None),
        "s3_bucket": _text(env, bucket_name),
        "s3_access_key_id": key_id,
        "s3_secret_access_key": secret,
    }
    missing = [name for name, value in zip(S3_VARIABLES, values.values(), strict=True) if not value]
    if missing and len(missing) < len(S3_VARIABLES):
        raise ConfigError(
            missing[0],
            f"{missing[0]} is not set: the blob store needs {', '.join(S3_VARIABLES)} together, or none of them",
        )
    if values["s3_bucket"] and not BUCKET.fullmatch(values["s3_bucket"]):
        raise ConfigError(bucket_name, f"{bucket_name} must be an S3 bucket name, got {values['s3_bucket']!r}")
    internal = _url(env, S3_INTERNAL_ENDPOINT, None)
    optional = {S3_INTERNAL_ENDPOINT: internal, **{name: _text(env, name) for name in S3_OPTIONAL}}
    for name, value in optional.items():
        if value and missing:
            raise ConfigError(
                name, f"{name} is set but the blob store is not: set {', '.join(S3_VARIABLES)} too, or unset it"
            )
    return {**values, "s3_internal_endpoint": internal, **_s3_provider(env, values["s3_endpoint"])}


def _s3_provider(env: Mapping[str, str], endpoint: str | None) -> dict:
    """The provider, region and addressing style of the store at ``endpoint``: the variables, else the provider's."""
    name = (_text(env, S3_PROVIDER) or DEFAULT_S3_PROVIDER).lower()
    provider = S3_PROVIDERS.get(name)
    if provider is None:
        raise ConfigError(S3_PROVIDER, f"{S3_PROVIDER} must be one of {', '.join(S3_PROVIDERS)}, got {name!r}")
    style = (_text(env, S3_ADDRESSING_STYLE) or provider.addressing_style).lower()
    if style not in ADDRESSING_STYLES:
        raise ConfigError(
            S3_ADDRESSING_STYLE, f"{S3_ADDRESSING_STYLE} must be {' or '.join(ADDRESSING_STYLES)}, got {style!r}"
        )
    region = (_text(env, S3_REGION) or "").lower() or provider.region
    if region is None and endpoint and provider.region_in_host:
        found = provider.region_in_host.fullmatch(urlsplit(endpoint).hostname or "")
        region = found["region"] if found else None
    if region is None:
        if endpoint:
            raise ConfigError(
                S3_REGION, f"{S3_REGION} is not set: provider {name} signs for the bucket's region, such as us-west-2"
            )
        region = "auto"  # no store configured: nothing is signed
    if not S3_REGION_NAME.fullmatch(region):
        raise ConfigError(S3_REGION, f"{S3_REGION} must be a region name such as us-east-1, got {region!r}")
    return {"s3_provider": name, "s3_region": region, "s3_addressing_style": style}


def load_blob_store(env: Mapping[str, str]) -> dict:
    """The blob store's HubConfig fields (BLOB_STORE_FIELDS) read from ``env`` alone, as load_config reads them, for
    ``hub storage``, which may describe a second store in a file; ConfigError as load_config raises it."""
    return _blob_store(env)


def _secrets_key(env: Mapping[str, str]) -> bytes | None:
    """EVO_HUB_SECRETS_KEY as its 32 bytes, registered as a secret before anything can fail; no error shows it."""
    name = "EVO_HUB_SECRETS_KEY"
    raw = _secret(env, name)
    if raw is None:
        return None
    if not SECRETS_KEY.fullmatch(raw):
        raise ConfigError(
            name,
            f"{name} must be {SECRETS_KEY_BYTES} bytes in base64url (43 characters of A-Z, a-z, 0-9, - and _), such as "
            "python -c 'import secrets; print(secrets.token_urlsafe(32))' prints",
        )
    key = base64.urlsafe_b64decode(raw.rstrip("=") + "=")
    register_secret(base64.b64encode(key).decode())  # the same key in standard base64, as a tool may print it
    return key


def _github_app(env: Mapping[str, str], variables: tuple[str, str] = GITHUB_APP_VARIABLES) -> tuple:
    """A GitHub App's ID and private key, both or neither, from ``variables``; the PEM and each of its lines are
    registered as secrets."""
    id_name, key_name = variables
    app_id = _text(env, id_name)
    raw = _secret(env, key_name)
    pem = None
    if raw is not None:
        pem = raw.replace("\\n", "\n").replace("\r\n", "\n").strip()
        match = PRIVATE_KEY_PEM.fullmatch(pem)
        if not match:
            raise ConfigError(
                key_name,
                f"{key_name} must be the App's private key, the whole .pem file GitHub gives, with line breaks or \\n "
                "between its lines",
            )
        register_secret(pem)
        for line in match.group(2).split("\n"):
            if len(line) >= 16:  # a line of base64 shows up alone in a repr or a partial dump
                register_secret(line)
        pem += "\n"
    if app_id is not None and not GITHUB_APP_ID.fullmatch(app_id):
        raise ConfigError(id_name, f"{id_name} must be the GitHub App's ID or its client ID (Iv...), got {app_id!r}")
    missing = [name for name, value in ((id_name, app_id), (key_name, pem)) if not value]
    if len(missing) == 1:
        raise ConfigError(
            missing[0], f"{missing[0]} is not set: the GitHub App needs {id_name} and {key_name} together, or neither"
        )
    return app_id, pem


def _apps(env: Mapping[str, str]) -> dict:
    """The two GitHub Apps: the workers' (EVO_HUB_GITHUB_APP_*) and the Curator's (EVO_HUB_CURATOR_APP_*)."""
    app_id, pem = _github_app(env)
    curator_id, curator_pem = _github_app(env, CURATOR_APP_VARIABLES)
    return {
        "github_app_id": app_id,
        "github_app_private_key": pem,
        "curator_app_id": curator_id,
        "curator_app_private_key": curator_pem,
    }


def _telegram(env: Mapping[str, str]) -> dict:
    """The bot's token and the webhook's secret, each registered as a secret before anything can fail; either may be
    missing, which turns the channel off. No error shows a value."""
    token_name, secret_name = TELEGRAM_VARIABLES
    token, secret = _secret(env, token_name), _secret(env, secret_name)
    if token is not None and not TELEGRAM_BOT_TOKEN.fullmatch(token):
        raise ConfigError(token_name, f"{token_name} must be the bot's token as BotFather gives it, <digits>:<secret>")
    if secret is not None and not TELEGRAM_WEBHOOK_SECRET.fullmatch(secret):
        raise ConfigError(secret_name, f"{secret_name} must be 1 to 256 characters of A-Z, a-z, 0-9, _ and -")
    if token is not None:
        register_secret(token.partition(":")[2])  # the part after the bot's id, as a tool may print it alone
    return {
        "telegram_bot_token": token,
        "telegram_webhook_secret": secret,
        "telegram_api_url": _url(env, "EVO_HUB_TELEGRAM_API_URL", DEFAULT_TELEGRAM_API_URL),
    }


def _vapid(env: Mapping[str, str]) -> dict:
    """The VAPID key, registered as a secret before anything can fail, and the subject; no error shows the key."""
    key_name, subject_name = VAPID_VARIABLES
    key = _secret(env, key_name)
    if key is not None:
        raw = base64.urlsafe_b64decode(key.rstrip("=") + "=") if VAPID_KEY.fullmatch(key) else b""
        if not 0 < int.from_bytes(raw, "big") < P256_ORDER:
            raise ConfigError(
                key_name,
                f"{key_name} must be the private key of a P-256 key pair, 32 bytes in base64url (43 characters of A-Z, "
                "a-z, 0-9, - and _), such as `npx web-push generate-vapid-keys` prints",
            )
        register_secret(base64.b64encode(raw).decode())  # the same key in standard base64, as a tool may print it
    subject = _text(env, subject_name)
    if subject is not None and not VAPID_SUBJECT.fullmatch(subject):
        raise ConfigError(subject_name, f"{subject_name} must be a mailto: or https: URL, got {subject!r}")
    return {"vapid_private_key": key, "vapid_subject": subject}


def _pkcs8(pem: str) -> tuple[bytes, str] | None:
    """The DER of the PKCS#8 key ``pem`` (with real line breaks), as Apple's .p8 file and a Google service account's
    private_key hold one, with the key's canonical PEM; each are registered as secrets, the lines of its base64 too.
    None when ``pem`` is no such key."""
    match = PRIVATE_KEY_PEM.fullmatch(pem.replace("\r\n", "\n").strip())
    if not match or match.group(1):  # PKCS#1 names its algorithm in the label; PKCS#8 names none
        return None
    lines = match.group(2).split("\n")
    try:
        der = base64.b64decode("".join(lines), validate=True)
    except ValueError:
        return None
    canonical = match.group(0) + "\n"
    for value in (pem, canonical, *[line for line in lines if len(line) >= 16]):
        register_secret(value)  # a line of base64 shows up alone in a repr or a partial dump
    return der, canonical


def _apns(env: Mapping[str, str]) -> dict:
    """The APNs key's ID, its team and its .p8, the key registered as a secret before anything can fail; any of them
    missing turns APNs off. No error shows the key."""
    id_name, team_name, key_name = APNS_VARIABLES
    raw = _secret(env, key_name)
    pem = None
    if raw is not None:
        found = _pkcs8(raw.replace("\\n", "\n"))
        if found is None or EC_KEY_OID not in found[0] or P256_OID not in found[0]:
            raise ConfigError(
                key_name,
                f"{key_name} must be the .p8 file of an APNs key, a P-256 key in PEM, with line breaks or \\n between "
                "its lines",
            )
        pem = found[1]
    found_ids = {name: _text(env, name) for name in (id_name, team_name)}
    for name, value in found_ids.items():
        if value is not None and not APPLE_ID.fullmatch(value):
            raise ConfigError(
                name, f"{name} must be 10 characters of A-Z and 0-9, as the Apple Developer account shows it"
            )
    return {"apns_key_id": found_ids[id_name], "apns_team_id": found_ids[team_name], "apns_private_key": pem}


def _service_account(raw: str) -> dict | None:
    """The JSON object of a service account's key file, given as JSON or as base64 of it; None for anything else."""
    text = raw
    if not raw.startswith("{"):
        try:
            text = base64.b64decode(raw, validate=True).decode()
        except ValueError:  # not base64, or not UTF-8 underneath
            return None
        register_secret(text)
    try:
        account = json.loads(text)
    except ValueError:
        return None
    return account if isinstance(account, dict) else None


def _fcm(env: Mapping[str, str]) -> dict:
    """The project, the email and the private key of the service account in EVO_HUB_FCM_SERVICE_ACCOUNT, registered
    as secrets with the key before anything can fail; unset turns FCM off. No error shows the key."""
    name = FCM_VARIABLE
    raw = _secret(env, name)
    if raw is None:
        return {"fcm_project_id": None, "fcm_client_email": None, "fcm_private_key": None}
    account = _service_account(raw)
    if account is None:
        raise ConfigError(
            name, f"{name} must be the JSON key file of a Google service account, on one line or in base64"
        )
    key = account.get("private_key")
    found = _pkcs8(key) if isinstance(key, str) else None
    project, email = account.get("project_id"), account.get("client_email")
    for field, good in (
        ("type", account.get("type") == "service_account"),
        ("private_key", found is not None and RSA_KEY_OID in found[0]),
        ("project_id", isinstance(project, str) and GOOGLE_PROJECT_ID.fullmatch(project) is not None),
        ("client_email", isinstance(email, str) and SERVICE_ACCOUNT_EMAIL.fullmatch(email) is not None),
    ):
        if not good:
            raise ConfigError(
                name,
                f"{name} must be the JSON key file of a Google service account: its {field} is missing or not one",
            )
    return {"fcm_project_id": project, "fcm_client_email": email, "fcm_private_key": found[1]}


def _plugins(env: Mapping[str, str]) -> dict:
    """The publishers of plugins the hub trusts, and the ids among them whose plugins may be core plugins."""
    name, core_name = "EVO_HUB_PLUGIN_PUBLISHERS", "EVO_HUB_PLUGIN_CORE_PUBLISHERS"
    try:
        publishers = parse_publishers(_text(env, name))
    except ValueError as exc:
        raise ConfigError(name, str(exc)) from None
    core = [part.strip() for part in (_text(env, core_name) or "").split(",") if part.strip()]
    known = {publisher.id for publisher in publishers}
    for publisher_id in core:
        if not PUBLISHER_ID.fullmatch(publisher_id):
            raise ConfigError(core_name, f"{core_name} lists publisher ids, such as acme, not {publisher_id!r}")
        if publisher_id not in known:
            raise ConfigError(
                core_name, f"{core_name} names {publisher_id}, which {name} does not list: a core publisher signs too"
            )
    url_name, token_name = PLUGIN_HOST_VARIABLES
    token = _secret(env, token_name, MIN_PLUGIN_HOST_TOKEN)
    problem = host_token_problem(token) if token else None
    if problem:
        raise ConfigError(token_name, f"{token_name} {problem}")
    locked_name, market_name = "EVO_HUB_PLUGIN_PUBLISHERS_LOCKED", "EVO_HUB_MARKET_DEFAULT_SOURCE"
    locked = (_text(env, locked_name) or "false").lower()
    if locked not in ("true", "false", "1", "0", "yes", "no"):
        raise ConfigError(locked_name, f"{locked_name} is true or false, not {locked!r}")
    market = env.get(market_name, DEFAULT_MARKET).strip()
    market = None if market.lower() in ("", "none") else market
    if market is not None and not MARKET_REPO.fullmatch(market):
        raise ConfigError(market_name, f"{market_name} is a GitHub repo OWNER/REPO, or none, not {market!r}")
    return {
        "plugin_publishers": publishers,
        "plugin_core_publishers": frozenset(core),
        "plugin_publishers_locked": locked in ("true", "1", "yes"),
        "market_default_source": market,
        "plugin_host_url": _url(env, url_name, None),
        "plugin_host_token": token,
    }


def _seller(env: Mapping[str, str]) -> dict:
    """What a seller's hub needs: its id, the key of its licences (registered as a secret before anything can fail; no
    error shows it), how buyers pay, and the project of its signals."""
    id_name, key_name, project_name = "EVO_HUB_SELLER_ID", "EVO_HUB_SELLER_KEY", "EVO_HUB_SELLER_SIGNAL_PROJECT"
    seller_id = _text(env, id_name)
    if seller_id is not None and not PUBLISHER_ID.fullmatch(seller_id):
        raise ConfigError(id_name, f"{id_name} is an id such as northwind: lower-case letters, digits and -")
    raw = _secret(env, key_name)
    key = None
    if raw is not None:
        try:
            key = base64.b64decode(raw, validate=True)
        except ValueError:
            key = b""
        if len(key) != SELLER_KEY_BYTES:
            raise ConfigError(
                key_name,
                f"{key_name} must be an Ed25519 seed, {SELLER_KEY_BYTES} bytes in base64, as `evo-agents hub market "
                "seller-key` writes it",
            )
    project = _text(env, project_name)
    if project is not None and not SELLER_PROJECT.fullmatch(project):
        raise ConfigError(project_name, f"{project_name} is the name of a project of the hub, not {project!r}")
    instructions = (env.get("EVO_HUB_SELLER_PAYMENT_INSTRUCTIONS") or "").replace("\\n", "\n").strip() or None
    return {
        "seller_id": seller_id,
        "seller_key": key,
        "seller_payment_instructions": instructions,
        "seller_signal_project": project,
    }


def _gateway(env: Mapping[str, str]) -> dict:
    """The model gateway's root secret, and where the api reaches it: the default address while the secret is set."""
    url_name, secret_name = GATEWAY_VARIABLES
    secret = _secret(env, secret_name, MIN_GATEWAY_SECRET)
    url = _url(env, url_name, None)
    return {"gateway_secret": secret, "gateway_url": (url or DEFAULT_GATEWAY_URL) if secret else None}


def _redis(env: Mapping[str, str]) -> str | None:
    """The shared cache's Redis (``evo_agents.hub.cache``), its password registered as a secret."""
    from evo_agents.hub import cache

    try:
        url = cache.redis_url(env)
    except cache.RedisUrlError as exc:
        raise ConfigError(cache.REDIS_VARIABLE, str(exc)) from None
    if url is not None:
        register_secret(urlsplit(url).password)
    return url


def _broker(env: Mapping[str, str]) -> str | None:
    """The event bus's broker (``evo_agents.hub.bus``), its password registered as a secret."""
    from evo_agents.hub import bus

    try:
        url = bus.broker_url(env)
    except bus.BrokerUrlError as exc:
        raise ConfigError(bus.BROKER_VARIABLE, str(exc)) from None
    if url is not None:
        register_secret(urlsplit(url).password)
    return url


def load_log_level(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    level = (_text(env, "EVO_HUB_LOG_LEVEL") or "INFO").upper()
    if level not in LOG_LEVELS:
        raise ConfigError("EVO_HUB_LOG_LEVEL", f"EVO_HUB_LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
    return level


def load_dsn(env: Mapping[str, str] | None = None, dsn: str | None = None) -> str:
    """The Postgres DSN from ``dsn`` (the --dsn flag) or EVO_HUB_DSN, its password registered as a secret."""
    env = os.environ if env is None else env
    value = (dsn or "").strip() or _text(env, "EVO_HUB_DSN")
    if not value:
        raise ConfigError(
            "EVO_HUB_DSN", "EVO_HUB_DSN is not set: set it to the postgresql:// URI of the hub database, or pass --dsn"
        )
    register_secret(dsn_password(value))
    register_secret(_text(env, "PGPASSWORD"))  # libpq falls back to it when the DSN has no password
    if "://" in value:
        scheme = value.split("://", 1)[0]
        if scheme not in ("postgresql", "postgres"):
            raise ConfigError("EVO_HUB_DSN", f"EVO_HUB_DSN must be a postgresql:// URI, not {scheme}://")
    elif "=" not in value:
        raise ConfigError("EVO_HUB_DSN", "EVO_HUB_DSN is neither a postgresql:// URI nor libpq key=value pairs")
    return value


def load_config(
    env: Mapping[str, str] | None = None,
    *,
    dsn: str | None = None,
    data_dir: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> HubConfig:
    """The server configuration; keyword arguments are command line flags and win over the variables."""
    env = os.environ if env is None else env
    dsn = load_dsn(env, dsn)
    sentry_dsn = _text(env, "EVO_HUB_SENTRY_DSN")
    register_secret(sentry_dsn)
    port = port if port is not None else _number(env, "EVO_HUB_PORT", DEFAULT_PORT)
    if not 1 <= port <= 65535:
        raise ConfigError("EVO_HUB_PORT", f"EVO_HUB_PORT (or --port) must be between 1 and 65535, got {port}")
    pool_min = _number(env, "EVO_HUB_POOL_MIN_SIZE", 1, minimum=0)
    pool_max = _number(env, "EVO_HUB_POOL_MAX_SIZE", 10, minimum=1)
    if pool_max < pool_min:
        raise ConfigError(
            "EVO_HUB_POOL_MAX_SIZE", f"EVO_HUB_POOL_MAX_SIZE ({pool_max}) is below the minimum ({pool_min})"
        )
    return HubConfig(
        dsn=dsn,
        data_dir=Path(data_dir or _text(env, "EVO_HUB_DATA_DIR") or DEFAULT_DATA_DIR).expanduser(),
        host=host or _text(env, "EVO_HUB_HOST") or DEFAULT_HOST,
        port=port,
        sentry_dsn=sentry_dsn,
        pool_min_size=pool_min,
        pool_max_size=pool_max,
        pool_timeout=_number(env, "EVO_HUB_POOL_TIMEOUT", 10.0, kind=float, minimum=0.1),
        heartbeat_pool_size=_number(env, "EVO_HUB_HEARTBEAT_POOL_SIZE", 3, minimum=1),
        admins=_admins(env),
        github_client_id=_text(env, "EVO_HUB_GITHUB_CLIENT_ID"),
        github_client_secret=_secret(env, "EVO_HUB_GITHUB_CLIENT_SECRET"),
        session_secret=_secret(env, "EVO_HUB_SESSION_SECRET", MIN_SESSION_SECRET),
        public_url=_url(env, "EVO_HUB_PUBLIC_URL", None),
        github_url=_url(env, "EVO_HUB_GITHUB_URL", DEFAULT_GITHUB_URL),
        github_api_url=_url(env, "EVO_HUB_GITHUB_API_URL", DEFAULT_GITHUB_API_URL),
        github_timeout=_number(env, "EVO_HUB_GITHUB_TIMEOUT", DEFAULT_GITHUB_TIMEOUT, kind=float, minimum=0.1),
        blob_concurrency=_blob_concurrency(env),
        kg_keep_artifacts=_kg_keep_artifacts(env),
        kg_upload_max_bytes=_kg_upload_max_bytes(env),
        kg_snapshot_dir=_path(env, "EVO_HUB_KG_SNAPSHOT_DIR"),
        kg_warm_bytes=_number(env, "EVO_HUB_KG_WARM_BYTES", None, minimum=1),
        **_kg_serve(env),
        run_log_days=_run_log_days(env),
        audit_days=_audit_days(env),
        transcript_days=_transcript_days(env),
        signal_days=_signal_days(env),
        worker_sample_days=_worker_sample_days(env),
        run_lease_seconds=_run_lease_seconds(env),
        decision_wait_seconds=_decision_wait_seconds(env),
        web_time_zone=_web_time_zone(env),
        forwarded_allow_ips=_forwarded_allow_ips(env),
        **_blob_store(env),
        secrets_key=_secrets_key(env),
        **_apps(env),
        **_telegram(env),
        **_vapid(env),
        **_apns(env),
        **_fcm(env),
        **_plugins(env),
        **_gateway(env),
        **_seller(env),
        broker_url=_broker(env),
        redis_url=_redis(env),
    )
