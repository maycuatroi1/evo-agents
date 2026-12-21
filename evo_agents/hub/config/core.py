"""Hub server configuration, read from ``EVO_HUB_*`` variables; a command line flag wins over its variable.

Standard library only. docs/hub.md lists the variables; a malformed one raises ConfigError naming it."""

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

# Here rather than in blobs.core, which needs boto3: this module is standard library only.
DEFAULT_BLOB_CONCURRENCY = 32
MAX_BLOB_CONCURRENCY = 256
DEFAULT_KG_KEEP_ARTIFACTS = 3
MAX_KG_KEEP_ARTIFACTS = 1000
DEFAULT_KG_UPLOAD_MAX_BYTES = 20 * 1024**3
MAX_KG_UPLOAD_MAX_BYTES = 600 * 1024**3
KG_FILES = "kg-files"
KG_FILES_ENV = "EVO_HUB_KG_FILES_DIR"
DEFAULT_RUN_LOG_DAYS = 30
MAX_RUN_LOG_DAYS = 3650
DEFAULT_AUDIT_DAYS = 365
MIN_AUDIT_DAYS = 30
MAX_AUDIT_DAYS = 3650
DEFAULT_TRANSCRIPT_DAYS = 365
MIN_TRANSCRIPT_DAYS = 30
MAX_TRANSCRIPT_DAYS = 3650
DEFAULT_SIGNAL_DAYS = 400
MIN_SIGNAL_DAYS = 30
MAX_SIGNAL_DAYS = 3650
DEFAULT_WORKER_SAMPLE_DAYS = 7
MAX_WORKER_SAMPLE_DAYS = 90
MIN_RUN_LEASE_SECONDS = 5
MAX_RUN_LEASE_SECONDS = 3600
MIN_DECISION_WAIT_SECONDS = 1
MAX_DECISION_WAIT_SECONDS = 7 * 86400
DEFAULT_WEB_TIME_ZONE = "Asia/Ho_Chi_Minh"

DEFAULT_DATA_DIR = "~/.evo/hub-server/cache"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
DEFAULT_GITHUB_URL = "https://github.com"
DEFAULT_GITHUB_API_URL = "https://api.github.com"
DEFAULT_GITHUB_TIMEOUT = 10.0
MIN_SESSION_SECRET = 32
MIN_PLUGIN_HOST_TOKEN = MIN_HOST_TOKEN
DEFAULT_GATEWAY_URL = "http://evo-agents-hub-gateway:20128"
MIN_GATEWAY_SECRET = 32
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
S3_INTERNAL_ENDPOINT = "EVO_HUB_S3_INTERNAL_ENDPOINT"
S3_PROVIDER = "EVO_HUB_S3_PROVIDER"
S3_REGION = "EVO_HUB_S3_REGION"
S3_ADDRESSING_STYLE = "EVO_HUB_S3_ADDRESSING_STYLE"
S3_OPTIONAL = (S3_PROVIDER, S3_REGION, S3_ADDRESSING_STYLE)
ADDRESSING_STYLES = ("path", "virtual")
S3_REGION_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


@dataclass(frozen=True)
class S3Provider:
    region: str | None
    addressing_style: str = "path"
    batch_delete: bool = True
    region_in_host: re.Pattern | None = None


S3_PROVIDERS = {
    "r2": S3Provider("auto"),
    "aws": S3Provider(
        None, "virtual", region_in_host=re.compile(r"s3[.-](?:dualstack\.)?(?P<region>[a-z0-9-]+)\.amazonaws\.com")
    ),
    # GCS's XML API has no DeleteObjects.
    "gcs": S3Provider("auto", batch_delete=False),
    "b2": S3Provider(None, region_in_host=re.compile(r"s3\.(?P<region>[a-z0-9-]+)\.backblazeb2\.com")),
    "minio": S3Provider("us-east-1"),
    "seaweedfs": S3Provider("us-east-1"),
    "other": S3Provider("us-east-1"),
}
DEFAULT_S3_PROVIDER = "r2"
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
SECRETS_KEY_BYTES = 32
SELLER_KEY_BYTES = 32
SELLER_PROJECT = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
SECRETS_KEY = re.compile(r"[A-Za-z0-9_-]{43}=?")
GITHUB_APP_ID = re.compile(r"[0-9]{1,20}|Iv[0-9A-Za-z.]{1,40}")
DEFAULT_TELEGRAM_API_URL = "https://api.telegram.org"
TELEGRAM_BOT_TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{20,100}")
TELEGRAM_WEBHOOK_SECRET = re.compile(r"[A-Za-z0-9_-]{1,256}")
VAPID_KEY = re.compile(r"[A-Za-z0-9_-]{43}=?")
# The order of P-256's group: a private scalar lies in [1, n - 1] (SEC 2, section 2.4.2).
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
VAPID_SUBJECT = re.compile(r"mailto:[^\s@]+@[^\s@]+|https://[^\s]+")
APPLE_ID = re.compile(r"[A-Z0-9]{10}")
# The DER of an elliptic-curve key on P-256 names both: id-ecPublicKey and prime256v1 (RFC 5480, section 2.1.1).
EC_KEY_OID, P256_OID = bytes.fromhex("06072a8648ce3d0201"), bytes.fromhex("06082a8648ce3d030107")
RSA_KEY_OID = bytes.fromhex("06092a864886f70d010101")
GOOGLE_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
SERVICE_ACCOUNT_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
DEFAULT_OAUTH_CLIENTS = (("claude.ai", "claude-ai@anthropic"),)
OAUTH_CLIENT_HOST = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
OAUTH_SINK = re.compile(r"[^\x00-\x1f\x7f,=]{1,100}")
PRIVATE_KEY_PEM = re.compile(
    r"-----BEGIN ((?:RSA )?)PRIVATE KEY-----\n([A-Za-z0-9+/=\n]+)\n-----END \1PRIVATE KEY-----"
)


@dataclass(frozen=True)
class HubConfig:
    dsn: str
    data_dir: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    sentry_dsn: str | None = None
    pool_min_size: int = 1
    pool_max_size: int = 10
    pool_timeout: float = 10.0
    heartbeat_pool_size: int = 3
    admins: frozenset[str] = frozenset()
    github_client_id: str | None = None
    github_client_secret: str | None = None
    session_secret: str | None = None
    public_url: str | None = None
    github_url: str = DEFAULT_GITHUB_URL
    github_api_url: str = DEFAULT_GITHUB_API_URL
    github_timeout: float = DEFAULT_GITHUB_TIMEOUT
    s3_endpoint: str | None = None
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_internal_endpoint: str | None = None
    s3_provider: str = DEFAULT_S3_PROVIDER
    s3_region: str = "auto"
    s3_addressing_style: str = "path"
    blob_concurrency: int = DEFAULT_BLOB_CONCURRENCY
    kg_keep_artifacts: int = DEFAULT_KG_KEEP_ARTIFACTS
    kg_upload_max_bytes: int = DEFAULT_KG_UPLOAD_MAX_BYTES
    kg_warm_bytes: int | None = None
    kg_files_dir: Path | None = None
    kg_process: bool = False
    run_log_days: int = DEFAULT_RUN_LOG_DAYS
    audit_days: int = DEFAULT_AUDIT_DAYS
    transcript_days: int = DEFAULT_TRANSCRIPT_DAYS
    signal_days: int = DEFAULT_SIGNAL_DAYS
    worker_sample_days: int = DEFAULT_WORKER_SAMPLE_DAYS
    run_lease_seconds: int = LEASE_SECONDS
    decision_wait_seconds: int = DECISION_WAIT_SECONDS
    web_time_zone: str = DEFAULT_WEB_TIME_ZONE
    forwarded_allow_ips: str | None = None
    secrets_key: bytes | None = None
    github_app_id: str | None = None
    github_app_private_key: str | None = None
    curator_app_id: str | None = None
    curator_app_private_key: str | None = None
    telegram_bot_token: str | None = None
    telegram_webhook_secret: str | None = None
    telegram_api_url: str = DEFAULT_TELEGRAM_API_URL
    vapid_private_key: str | None = None
    vapid_subject: str | None = None
    apns_key_id: str | None = None
    apns_team_id: str | None = None
    apns_private_key: str | None = None
    fcm_project_id: str | None = None
    fcm_client_email: str | None = None
    fcm_private_key: str | None = None
    plugin_publishers: tuple[Publisher, ...] = ()
    plugin_core_publishers: frozenset[str] = frozenset()
    plugin_publishers_locked: bool = False
    market_default_source: str | None = None
    plugin_host_url: str | None = None
    plugin_host_token: str | None = None
    gateway_url: str | None = None
    seller_id: str | None = None
    seller_key: bytes | None = None
    seller_payment_instructions: str | None = None
    seller_signal_project: str | None = None
    gateway_secret: str | None = None
    broker_url: str | None = None
    redis_url: str | None = None
    oauth_clients: tuple[tuple[str, str], ...] = DEFAULT_OAUTH_CLIENTS

    def __repr__(self) -> str:  # the DSNs and secrets are credentials; keep them out of tracebacks and debug output
        return f"HubConfig(data_dir={str(self.data_dir)!r}, host={self.host!r}, port={self.port})"

    def oauth_sink(self, host: str) -> str | None:
        return dict(self.oauth_clients).get(host.lower())

    @property
    def kg_files(self) -> Path:
        return self.kg_files_dir or self.data_dir / KG_FILES

    def is_admin(self, login: str | None) -> bool:
        return login is not None and login.lower() in self.admins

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
        return self.web_login.missing()

    def blob_store_missing(self) -> list[str]:
        return self.blob_store.missing()

    def credentials_missing(self) -> list[str]:
        return self.credentials.missing()

    def plugin_host_missing(self) -> list[str]:
        return self.plugins.missing()

    def gateway_missing(self) -> list[str]:
        return self.gateway.missing()

    def telegram_missing(self) -> list[str]:
        return self.telegram.missing()

    @property
    def push_subject(self) -> str | None:
        return self.vapid_subject or self.public_url

    def webpush_missing(self) -> list[str]:
        return self.push.webpush_missing(self.push_subject)

    def apns_missing(self) -> list[str]:
        return self.push.apns_missing()

    def fcm_missing(self) -> list[str]:
        return self.push.fcm_missing()

    def github_app_missing(self) -> list[str]:
        return self.github_apps.missing()

    def curator_app_missing(self) -> list[str]:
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


def _path(env: Mapping[str, str], name: str) -> Path | None:
    value = _text(env, name)
    return Path(value).expanduser() if value else None


def kg_files_of(data_dir: Path, env: Mapping[str, str] | None = None) -> Path:
    return _path(os.environ if env is None else env, KG_FILES_ENV) or Path(data_dir) / KG_FILES


def _kg_process(env: Mapping[str, str]) -> bool:
    name = "EVO_HUB_KG_PROCESS"
    value = (_text(env, name) or "true").lower()
    if value not in ("true", "false", "1", "0", "yes", "no"):
        raise ConfigError(name, f"{name} is true or false, not {value!r}")
    return value in ("true", "1", "yes")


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


def _oauth_clients(env: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    name = "EVO_HUB_OAUTH_CLIENTS"
    clients = dict(DEFAULT_OAUTH_CLIENTS)
    for entry in (part.strip() for part in (_text(env, name) or "").split(",")):
        if not entry:
            continue
        host, _, sink = (piece.strip() for piece in entry.partition("="))
        if not OAUTH_CLIENT_HOST.fullmatch(host) or not OAUTH_SINK.fullmatch(sink):
            raise ConfigError(name, f"{name} lists HOST=SINK pairs such as lumen.example=lumen-agent, got {entry!r}")
        clients[host.lower()] = sink
    return tuple(sorted(clients.items()))


def _admins(env: Mapping[str, str]) -> frozenset[str]:
    logins = [part.strip() for part in (_text(env, "EVO_HUB_ADMINS") or "").split(",") if part.strip()]
    for login in logins:
        if not LOGIN.fullmatch(login):
            raise ConfigError("EVO_HUB_ADMINS", f"EVO_HUB_ADMINS must list GitHub logins, got {login!r}")
    return frozenset(login.lower() for login in logins)


def _blob_store(env: Mapping[str, str]) -> dict:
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
        region = "auto"
    if not S3_REGION_NAME.fullmatch(region):
        raise ConfigError(S3_REGION, f"{S3_REGION} must be a region name such as us-east-1, got {region!r}")
    return {"s3_provider": name, "s3_region": region, "s3_addressing_style": style}


def load_blob_store(env: Mapping[str, str]) -> dict:
    return _blob_store(env)


def _secrets_key(env: Mapping[str, str]) -> bytes | None:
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
            if len(line) >= 16:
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
    app_id, pem = _github_app(env)
    curator_id, curator_pem = _github_app(env, CURATOR_APP_VARIABLES)
    return {
        "github_app_id": app_id,
        "github_app_private_key": pem,
        "curator_app_id": curator_id,
        "curator_app_private_key": curator_pem,
    }


def _telegram(env: Mapping[str, str]) -> dict:
    token_name, secret_name = TELEGRAM_VARIABLES
    token, secret = _secret(env, token_name), _secret(env, secret_name)
    if token is not None and not TELEGRAM_BOT_TOKEN.fullmatch(token):
        raise ConfigError(token_name, f"{token_name} must be the bot's token as BotFather gives it, <digits>:<secret>")
    if secret is not None and not TELEGRAM_WEBHOOK_SECRET.fullmatch(secret):
        raise ConfigError(secret_name, f"{secret_name} must be 1 to 256 characters of A-Z, a-z, 0-9, _ and -")
    if token is not None:
        register_secret(token.partition(":")[2])
    return {
        "telegram_bot_token": token,
        "telegram_webhook_secret": secret,
        "telegram_api_url": _url(env, "EVO_HUB_TELEGRAM_API_URL", DEFAULT_TELEGRAM_API_URL),
    }


def _vapid(env: Mapping[str, str]) -> dict:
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
    match = PRIVATE_KEY_PEM.fullmatch(pem.replace("\r\n", "\n").strip())
    if not match or match.group(1):
        return None
    lines = match.group(2).split("\n")
    try:
        der = base64.b64decode("".join(lines), validate=True)
    except ValueError:
        return None
    canonical = match.group(0) + "\n"
    for value in (pem, canonical, *[line for line in lines if len(line) >= 16]):
        register_secret(value)
    return der, canonical


def _apns(env: Mapping[str, str]) -> dict:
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
    text = raw
    if not raw.startswith("{"):
        try:
            text = base64.b64decode(raw, validate=True).decode()
        except ValueError:
            return None
        register_secret(text)
    try:
        account = json.loads(text)
    except ValueError:
        return None
    return account if isinstance(account, dict) else None


def _fcm(env: Mapping[str, str]) -> dict:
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
    url_name, secret_name = GATEWAY_VARIABLES
    secret = _secret(env, secret_name, MIN_GATEWAY_SECRET)
    url = _url(env, url_name, None)
    return {"gateway_secret": secret, "gateway_url": (url or DEFAULT_GATEWAY_URL) if secret else None}


def _redis(env: Mapping[str, str]) -> str | None:
    from evo_agents.hub import cache

    try:
        url = cache.redis_url(env)
    except cache.RedisUrlError as exc:
        raise ConfigError(cache.REDIS_VARIABLE, str(exc)) from None
    if url is not None:
        register_secret(urlsplit(url).password)
    return url


def _broker(env: Mapping[str, str]) -> str | None:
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
        kg_warm_bytes=_number(env, "EVO_HUB_KG_WARM_BYTES", None, minimum=1),
        kg_files_dir=_path(env, KG_FILES_ENV),
        kg_process=_kg_process(env),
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
        oauth_clients=_oauth_clients(env),
    )
