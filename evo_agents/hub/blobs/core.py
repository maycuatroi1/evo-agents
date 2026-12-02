"""The blob store: content-addressed objects in a private bucket on Cloudflare R2, or on any other service with an S3
API (Amazon S3, Google Cloud Storage, Backblaze B2, MinIO, SeaweedFS), reached through that API. The provider presets of
``evo_agents.hub.config.core.S3_PROVIDERS`` say what differs between them: the region the requests are signed for, the
addressing style of their URLs, and whether the service deletes many keys in one call.

Keys in the bucket:

- ``blobs/sha256/<sha256>``: a blob. Only the hub writes there, and only bytes whose SHA-256 it computed itself.
  Every project holding the blob shares the object; the ``blobs`` table says which projects hold it.
- ``uploads/<upload_id>``: where a client PUTs one upload, through a presigned URL that works for UPLOAD_TTL and
  signs the declared Content-Length.
- ``uploads/<upload_id>.sealed``: the hub's own copy of an upload, made when it is committed. The hub hashes the
  sealed copy and copies that one to the blob key, so a client that PUTs again while its URL still works cannot
  slip other bytes in between the check and the copy.
- ``kg-archives/<upload_id>``: an archive a writer uploads as a source of a project's graph (``hub kg upload``,
  ``evo_agents.hub.server.kg.routes.uploads``), too large for one PUT behind a proxy that caps a request's body. The client
  sends it as an S3 multipart upload, one presigned URL per part of PART_SIZE; the store keeps the parts it has, so a
  client that was cut off asks which ones and sends only the others. A multipart upload not completed after
  STALE_AFTER is aborted by the cleanup job (``evo_agents.hub.kg.build.upload_prune``).
- ``plugin-files/<plugin>/<project>/<name>``: a file a core plugin keeps for a project that enables it, an image
  of at most 10 MiB (``put_file`` of the core plugin API, ``evo_agents.hub.server.core_plugin_api.service.files``).
  The plugin names it and replaces or deletes it; nothing else writes there, and no cleanup job removes it.

R2 keeps no SHA-256 of a whole object (only CRC64NVME), so the hub reads every upload back to hash it, streaming it
in CHUNK pieces rather than holding it whole. Whatever is under ``uploads/`` after STALE_AFTER is removed by the
worker's cleanup job.

Committing is bound by the store's round trips, not by hashing: R2 answered each call in about 250 ms on the hub's
deployment, so a commit makes as few calls per upload as the checks allow (``seal`` copies then reads, ``publish``
copies; three in all for a blob new to the hub) and works on several uploads at once. ``concurrency`` caps the uploads
being sealed or published at the same time in one process, every request together, so concurrent commits share the
bound instead of multiplying it; the connection pool is sized from it.

Transient failures (connection errors, timeouts, throttling, 5xx) are retried by botocore in its standard mode, with
exponential backoff and jitter; reading an object's body is retried here. What still fails raises
BlobStoreUnavailable, which the routes answer with 503. The health check has a client of its own that does not retry
and gives up after HEALTH_TIMEOUT. A presigned URL is a bearer credential until it expires: it goes to the caller
and never into a log line, and the log filter masks SigV4 signatures and key ids anyway.

The store can have two addresses: ``endpoint``, where clients reach it and which every presigned URL names (SigV4
signs its host), and ``internal_endpoint``, where the hub's own calls go when it is set (EVO_HUB_S3_INTERNAL_ENDPOINT).
A hub whose public store address sits behind a proxy that caps a request's body, as Cloudflare does at 100 MB, then
writes a large built graph to the store directly.

Every call blocks; the server runs them with ``asyncio.to_thread``. ``evo-agents hub storage`` checks a store and
copies the blobs of one store to another (``evo_agents.hub.blobs.migrate``).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO, TypeVar

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ParamValidationError

from evo_agents.hub import attachments, outputs
from evo_agents.hub.config.core import (
    BLOB_STORE_FIELDS,
    DEFAULT_BLOB_CONCURRENCY,
    MAX_BLOB_CONCURRENCY,
    S3_PROVIDERS,
    HubConfig,
)
from evo_agents.infra.retry import Exponential, RetryPolicy
from evo_agents.plugins.bundle import KIND as PLUGIN_KIND
from evo_agents.plugins.bundle import MAX_BUNDLE as MAX_PLUGIN_BUNDLE

log = logging.getLogger(__name__)
_T = TypeVar("_T")

REGION = "auto"  # what Cloudflare documents for R2, the default provider; the signature carries it, R2 ignores it
BLOB_PREFIX = "blobs/sha256/"
UPLOAD_PREFIX = "uploads/"
SEALED_SUFFIX = ".sealed"
UPLOAD_TTL = timedelta(minutes=15)  # how long a presigned PUT works
GET_TTL = timedelta(minutes=5)  # how long a presigned GET works unless the caller asks for less
MAX_GET_TTL = timedelta(minutes=15)
ATTACHMENT_NAME = re.compile(r"[A-Za-z0-9._-]{1,200}")  # what a presigned GET may name its download
STALE_AFTER = timedelta(hours=24)  # an upload not committed by then is removed, object and row
MiB = 1024 * 1024
KIND_LIMITS = {
    "skill-bundle": 10 * MiB,  # a skill's tar.gz; skill_versions.size has the same bound
    "kg-log": 256 * MiB,  # the jsonl.gz log of one connector run
    "kg-blob": 64 * MiB,  # a source file a run log refers to
    "run-log": 64 * MiB,  # the whole log of one run of a plan step, which its worker uploads when the run ends
    "run-diff": 8 * MiB,  # the diff of that run's commits
    "transcript": 48
    * MiB,  # a part of a session's transcript, gzip of its redacted lines (evo_agents.hub.sessions.transcripts)
    outputs.KIND: outputs.MAX_FILE_BYTES,  # a file a run's agent made, an output of the run (evo_agents.hub.outputs)
    attachments.KIND: attachments.MAX_FILE_BYTES,  # a file a person attached to a message (evo_agents.hub.attachments)
    PLUGIN_KIND: MAX_PLUGIN_BUNDLE,  # a plugin's tar.gz, which the hub holds itself (evo_agents.plugins.bundle)
    "browser-profile": 64 * MiB,  # one version of a browser identity's profile, sealed (browser.service.profiles)
}
HUB_ONLY_KINDS = frozenset({"browser-profile"})  # what only the hub puts, never a client through an upload URL
UPLOAD_KINDS = tuple(kind for kind in KIND_LIMITS if kind not in HUB_ONLY_KINDS)  # what a client may upload
SHA256 = re.compile(r"[0-9a-f]{64}")
CHUNK = 1 * MiB
ATTEMPTS = 4  # per S3 call, the first one included
READ_ATTEMPTS = 3  # per streamed read of an object's body
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 60.0
HEALTH_TIMEOUT = 3.0
PARALLEL = 16  # objects the worker fetches at once for one build (kg_build)
DEFAULT_CONCURRENCY = DEFAULT_BLOB_CONCURRENCY  # uploads one process seals or publishes at once, every commit together
MAX_CONCURRENCY = MAX_BLOB_CONCURRENCY
DELETE_BATCH = 1000  # the most keys DeleteObjects takes
ARCHIVE_PREFIX = "kg-archives/"
ITEMS_SUFFIX = ".items.jsonl.gz"  # the items an archive gave, next to it (``items_key``)
PLUGIN_FILES_PREFIX = "plugin-files/"
PLUGIN_FILE_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")  # the plugin, the project and the name of a file
PART_SIZE = 64 * MiB  # one part of an archive's multipart upload, below the 100 MB a proxy such as Cloudflare takes
MAX_PARTS = 10_000  # the most parts S3 takes in one multipart upload


class BlobStoreUnavailable(RuntimeError):
    """The blob store did not answer, or refused the hub's request, after the retries."""


@dataclass(frozen=True)
class Upload:
    upload_id: str
    sha256: str
    size: int
    kind: str


@dataclass(frozen=True)
class Verdict:
    upload: Upload
    problem: str | None  # None when the sealed copy has the declared size and SHA-256


def blob_key(sha256: str) -> str:
    if not SHA256.fullmatch(sha256):
        raise ValueError(f"not a hex SHA-256: {sha256!r}")
    return BLOB_PREFIX + sha256


def upload_key(upload_id: str) -> str:
    return UPLOAD_PREFIX + str(uuid.UUID(upload_id))


def sealed_key(upload_id: str) -> str:
    return upload_key(upload_id) + SEALED_SUFFIX


def archive_key(upload_id: str) -> str:
    return ARCHIVE_PREFIX + str(uuid.UUID(upload_id))


def items_key(object_key: str) -> str:
    """Where the items read from the archive at ``object_key`` are kept: gzipped JSON Lines next to it."""
    return object_key + ITEMS_SUFFIX


def plugin_folder(plugin: str, project: str) -> str:
    """The folder of core plugin ``plugin`` in project ``project``, ending with a slash."""
    for part in (plugin, project):
        if not PLUGIN_FILE_PART.fullmatch(part):
            raise ValueError(f"not a part of a plugin's folder: {part!r}")
    return f"{PLUGIN_FILES_PREFIX}{plugin}/{project}/"


def plugin_file_key(plugin: str, project: str, name: str) -> str:
    """The key of file ``name`` in the folder of core plugin ``plugin`` in project ``project``."""
    if not PLUGIN_FILE_PART.fullmatch(name):
        raise ValueError(f"not the name of a plugin's file: {name!r}")
    return plugin_folder(plugin, project) + name


def new_upload_id() -> str:
    return str(uuid.uuid4())


def _error_code(exc: Exception) -> str:
    if isinstance(exc, ClientError):
        return str(
            exc.response.get("Error", {}).get("Code") or exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        )
    return type(exc).__name__


def _missing(exc: ClientError) -> bool:
    """A 404 about the object or multipart upload; a missing bucket is a configuration problem, not a missing object."""
    code = exc.response.get("Error", {}).get("Code")
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in ("NoSuchKey", "NoSuchUpload", "NotFound", "404") or (status == 404 and code != "NoSuchBucket")


class _CutOff(Exception):
    """The body of an object was cut off on the way (``error``): it is read again from the start."""

    def __init__(self, error: Exception):
        super().__init__(str(error))
        self.error = error


# a body cut off on the way is read again after 0.5 s, then 1 s: READ_ATTEMPTS reads in all
READ_RETRY = RetryPolicy(Exponential(0.5, 60.0), tries=READ_ATTEMPTS, retry_on=(_CutOff,))


def _read_again(cut: BaseException, seconds: float) -> None:
    error = cut.error if isinstance(cut, _CutOff) else Exception(str(cut))
    log.info("reading a blob was cut off; reading it again", extra={"error": _error_code(error)})


def _read(once: Callable[[], _T]) -> _T:
    """``once()``, a streamed read of an object's body, read again while it is cut off (READ_RETRY);
    BlobStoreUnavailable once the last try was cut off too."""
    try:
        return READ_RETRY.call(once, retrying=_read_again)
    except _CutOff as cut:
        raise _unavailable("GetObject", cut.error) from None


def _unavailable(operation: str, exc: Exception) -> BlobStoreUnavailable:
    # The code only: botocore's messages name the endpoint and the key, never a credential, but stay out anyway.
    code = _error_code(exc)
    log.warning("blob store call failed", extra={"operation": operation, "error": code})
    return BlobStoreUnavailable(f"the blob store did not complete {operation} ({code})")


class BlobStore:
    """One bucket on an S3 API. Thread-safe: boto3 clients are."""

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        *,
        attempts: int = ATTEMPTS,
        connect_timeout: float = CONNECT_TIMEOUT,
        read_timeout: float = READ_TIMEOUT,
        concurrency: int = DEFAULT_CONCURRENCY,
        internal_endpoint: str | None = None,
        region: str = REGION,
        addressing_style: str = "path",
        batch_delete: bool = True,
    ):
        if not 1 <= concurrency <= MAX_CONCURRENCY:
            raise ValueError(f"the blob store's concurrency is between 1 and {MAX_CONCURRENCY}, not {concurrency}")
        self.endpoint = endpoint  # what presigned URLs name
        self.internal_endpoint = internal_endpoint or endpoint  # where the hub's own calls go
        self.bucket = bucket
        self.region = region
        self.concurrency = concurrency
        self.batch_delete = batch_delete
        self._slots = threading.BoundedSemaphore(concurrency)  # shared by every commit of this process
        session = boto3.session.Session()
        common = {
            "signature_version": "s3v4",
            "s3": {"addressing_style": addressing_style},
            # R2 does not take every checksum boto3 >= 1.36 sends by default; Cloudflare documents this setting. Nor do
            # GCS, B2 or older MinIO and SeaweedFS, and AWS takes the requests without them.
            "request_checksum_calculation": "when_required",
            "response_checksum_validation": "when_required",
        }

        def client(url: str, **config):
            return session.client(
                "s3",
                endpoint_url=url,
                region_name=region,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                config=Config(**common, **config),
            )

        self._s3 = client(
            self.internal_endpoint,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            retries={"mode": "standard", "total_max_attempts": attempts},
            # the commits' bounded work, and room for what runs outside it: a log read, a build's fetches, a delete
            max_pool_connections=concurrency + PARALLEL,
        )
        self._probe = client(
            self.internal_endpoint,
            connect_timeout=HEALTH_TIMEOUT,
            read_timeout=HEALTH_TIMEOUT,
            retries={"mode": "standard", "total_max_attempts": 1},
        )
        # Signs the presigned URLs, locally, for the address clients reach; it never calls the store.
        self._signer = self._s3 if self.internal_endpoint == endpoint else client(endpoint)

    def __repr__(self) -> str:  # the key pair stays out of tracebacks and debug output
        return f"BlobStore(endpoint={self.endpoint!r}, bucket={self.bucket!r})"

    def close(self) -> None:
        """Close the clients' connection pools."""
        self._s3.close()
        self._probe.close()
        if self._signer is not self._s3:
            self._signer.close()

    @classmethod
    def from_config(cls, config: HubConfig) -> BlobStore | None:
        """The store EVO_HUB_S3_* configure, or None when they are not set."""
        if config.blob_store_missing():
            return None
        settings = {name: getattr(config, name) for name in BLOB_STORE_FIELDS}
        return cls.from_settings(settings, concurrency=config.blob_concurrency)

    @classmethod
    def from_settings(cls, settings: Mapping, *, concurrency: int = DEFAULT_CONCURRENCY) -> BlobStore | None:
        """The store of ``settings``, the BLOB_STORE_FIELDS as ``config.load_blob_store`` reads them; None when they
        name no store."""
        if not settings.get("s3_endpoint"):
            return None
        return cls(
            settings["s3_endpoint"],
            settings["s3_bucket"],
            settings["s3_access_key_id"],
            settings["s3_secret_access_key"],
            concurrency=concurrency,
            internal_endpoint=settings.get("s3_internal_endpoint"),
            region=settings.get("s3_region") or REGION,
            addressing_style=settings.get("s3_addressing_style") or "path",
            batch_delete=S3_PROVIDERS[settings.get("s3_provider") or "r2"].batch_delete,
        )

    def _call(self, operation: str, method: str, **params):
        """One S3 call with botocore's retries; None when the object it names does not exist."""
        try:
            return getattr(self._s3, method)(Bucket=self.bucket, **params)
        except ClientError as exc:
            if _missing(exc):
                return None
            raise _unavailable(operation, exc) from None
        except ParamValidationError:
            raise  # a bug in the hub, not an outage
        except BotoCoreError as exc:
            raise _unavailable(operation, exc) from None

    # Health

    def check(self) -> None:
        """HeadBucket, once, within HEALTH_TIMEOUT; BlobStoreUnavailable when the bucket does not answer."""
        try:
            self._probe.head_bucket(Bucket=self.bucket)
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("HeadBucket", exc) from None

    def ensure_bucket(self) -> bool:
        """Create the bucket when it does not exist; True when this call created it. For ``hub storage check``, which
        an operator runs on a new store: the hub itself never creates a bucket."""
        try:
            self._s3.head_bucket(Bucket=self.bucket)
            return False
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
                raise _unavailable("HeadBucket", exc) from None
        except BotoCoreError as exc:
            raise _unavailable("HeadBucket", exc) from None
        params = {"Bucket": self.bucket}
        if self.region not in ("auto", "us-east-1"):  # S3 takes us-east-1 only without a location
            params["CreateBucketConfiguration"] = {"LocationConstraint": self.region}
        try:
            self._s3.create_bucket(**params)
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("CreateBucket", exc) from None
        return True

    async def status(self) -> str:
        """``ok`` or ``unavailable``, for /v1/health."""
        try:
            await asyncio.wait_for(asyncio.to_thread(self.check), HEALTH_TIMEOUT + 1)
        except (BlobStoreUnavailable, TimeoutError):
            return "unavailable"
        return "ok"

    # Presigned URLs: computed locally, no call to the store

    def presign_put(self, upload_id: str, size: int) -> str:
        """A PUT of exactly ``size`` bytes to the upload's key, working for UPLOAD_TTL."""
        params = {"Bucket": self.bucket, "Key": upload_key(upload_id), "ContentLength": size}
        return self._signer.generate_presigned_url(
            "put_object", Params=params, ExpiresIn=int(UPLOAD_TTL.total_seconds())
        )

    def presign_get(self, sha256: str, expires: timedelta = GET_TTL, *, filename: str | None = None) -> str:
        """A GET of blob ``sha256``, working for ``expires`` (at most MAX_GET_TTL). The caller must have checked that
        the requester may see what refers to the blob: the URL itself checks nothing. With ``filename`` (letters,
        digits and ``._-`` only), the store answers as an attachment of that name, so a browser saves the file."""
        if not timedelta(seconds=1) <= expires <= MAX_GET_TTL:
            raise ValueError(f"a presigned GET works between 1 second and {MAX_GET_TTL}, not {expires}")
        params = {"Bucket": self.bucket, "Key": blob_key(sha256)}
        if filename is not None:
            if not ATTACHMENT_NAME.fullmatch(filename):
                raise ValueError(f"an attachment name is 1 to 200 of [A-Za-z0-9._-], not {filename!r}")
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'
        return self._signer.generate_presigned_url("get_object", Params=params, ExpiresIn=int(expires.total_seconds()))

    # Objects

    def size(self, key: str) -> int | None:
        """The size of the object at ``key``, None when there is none."""
        head = self._call("HeadObject", "head_object", Key=key)
        return None if head is None else int(head["ContentLength"])

    def has_blob(self, sha256: str) -> bool:
        return self.size(blob_key(sha256)) is not None

    def hash(self, key: str, limit: int) -> tuple[str, int] | None:
        """The SHA-256 and size of the object at ``key``, streamed in CHUNK pieces and reading at most ``limit`` + 1
        bytes; None when there is none. An object the store says is larger than ``limit`` is not read at all: its size
        comes back with an empty digest. A body cut off on the way is read again from the start."""

        def once() -> tuple[str, int] | None:
            response = self._call("GetObject", "get_object", Key=key)
            if response is None:
                return None
            body = response["Body"]
            length = response.get("ContentLength")
            if isinstance(length, int) and length > limit:
                body.close()
                return "", length
            digest = hashlib.sha256()
            read = 0
            try:
                for chunk in body.iter_chunks(CHUNK):
                    read += len(chunk)
                    if read > limit:  # the size is wrong already; the rest does not change that
                        break
                    digest.update(chunk)
                return digest.hexdigest(), read
            except (BotoCoreError, OSError) as exc:
                raise _CutOff(exc) from None
            finally:
                body.close()

        return _read(once)

    def fetch(self, key: str, sink: BinaryIO, limit: int) -> tuple[str, int] | None:
        """Write the object at ``key`` into ``sink`` (a binary file open for writing, from its start), reading at most
        ``limit`` + 1 bytes and writing at most ``limit``; its SHA-256 and size, None when there is none. A body cut off
        on the way is written again from the start, ``sink`` emptied first. The caller compares both with what it
        expects before trusting what ``sink`` holds: a size over ``limit`` means the object is larger. For a caller
        that has checked the requester may see what refers to the object."""

        def once() -> tuple[str, int] | None:
            response = self._call("GetObject", "get_object", Key=key)
            if response is None:
                return None
            body = response["Body"]
            digest = hashlib.sha256()
            read = 0
            try:
                sink.seek(0)
                sink.truncate()
                for chunk in body.iter_chunks(CHUNK):
                    read += len(chunk)
                    if read > limit:  # the size is wrong already; the rest does not change that
                        break
                    digest.update(chunk)
                    sink.write(chunk)
                return digest.hexdigest(), read
            # Not every OSError: one from writing to ``sink`` (a full disk) is the caller's, not the blob store's.
            except (BotoCoreError, ConnectionError, TimeoutError) as exc:
                raise _CutOff(exc) from None
            finally:
                body.close()

        return _read(once)

    def open_range(self, sha256: str, first: int | None = None, last: int | None = None):
        """(an iterator of the bytes of blob ``sha256`` in CHUNK pieces, their count): bytes ``first`` to ``last``
        (both included; ``last`` None: to the end) or the whole blob, as the store reads them; None when there is no
        such blob. The iterator closes the store's answer once read, or once closed itself; a body cut off on the way
        raises BlobStoreUnavailable from it, as the answer has started by then. For a caller that has checked the
        requester may see what refers to the blob, and that the range lies inside it."""
        params = {"Key": blob_key(sha256)}
        if first is not None:
            params["Range"] = f"bytes={first}-{'' if last is None else last}"
        response = self._call("GetObject", "get_object", **params)
        if response is None:
            return None
        body = response["Body"]

        def chunks():
            try:
                yield from body.iter_chunks(CHUNK)
            except (BotoCoreError, ConnectionError, TimeoutError) as exc:
                raise _unavailable("GetObject", exc) from None
            finally:
                body.close()

        return chunks(), int(response["ContentLength"])

    def put_file(self, sha256: str, path: Path, *, replace: bool = False) -> bool:
        """Store the file at ``path`` as blob ``sha256``, which the caller computed from these very bytes, unless the
        blob is there already; with ``replace``, whether it is there or not. True when this call wrote it."""
        key = blob_key(sha256)
        if not replace and self.size(key) is not None:
            return False
        size = path.stat().st_size
        with open(path, "rb") as handle:
            self._call("PutObject", "put_object", Key=key, Body=handle, ContentLength=size)
        if self.size(key) != size:
            raise BlobStoreUnavailable(f"blob {sha256} does not have its {size} bytes after it was written")
        return True

    def put_object(self, key: str, path: Path) -> None:
        """Store the file at ``path`` at ``key``, a key of the hub's own outside ``blobs/`` (the items an upload's
        archive gave, ``items_key``), replacing what is there."""
        size = path.stat().st_size
        with open(path, "rb") as handle:
            self._call("PutObject", "put_object", Key=key, Body=handle, ContentLength=size)
        if self.size(key) != size:
            raise BlobStoreUnavailable(f"object {key} does not have its {size} bytes after it was written")

    def copy(self, source: str, target: str) -> bool:
        """Copy ``source`` to ``target`` inside the bucket; False when ``source`` does not exist."""
        source_ref = {"Bucket": self.bucket, "Key": source}
        return self._call("CopyObject", "copy_object", Key=target, CopySource=source_ref) is not None

    def delete(self, keys: Iterable[str]) -> None:
        """Delete ``keys``; a key that does not exist is not an error. On a store without DeleteObjects, one call per
        key, ``concurrency`` at a time."""
        keys = sorted(set(keys))
        if not self.batch_delete:
            self._each(lambda key: self._call("DeleteObject", "delete_object", Key=key), keys)
            return
        for start in range(0, len(keys), DELETE_BATCH):
            batch = [{"Key": key} for key in keys[start : start + DELETE_BATCH]]
            result = self._call("DeleteObjects", "delete_objects", Delete={"Objects": batch, "Quiet": True})
            errors = (result or {}).get("Errors") or []
            if errors:
                codes = sorted({str(error.get("Code")) for error in errors})
                raise _unavailable("DeleteObjects", RuntimeError(f"{len(errors)} keys not deleted: {', '.join(codes)}"))

    def list_keys(self, prefix: str) -> Iterator[tuple[str, int]]:
        """(key, size) of every object under ``prefix``, in the store's order, a page of 1000 per call."""
        try:
            for page in self._s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
                for item in page.get("Contents", []):
                    yield item["Key"], int(item["Size"])
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("ListObjectsV2", exc) from None

    def blobs(self) -> Iterator[tuple[str, int]]:
        """(sha256, size) of every blob in the bucket; an object under ``blobs/sha256/`` whose name is no SHA-256 is
        left out."""
        for key, size in self.list_keys(BLOB_PREFIX):
            sha256 = key.removeprefix(BLOB_PREFIX)
            if SHA256.fullmatch(sha256):
                yield sha256, size

    # Uploads

    def _each(self, func: Callable, items: Sequence) -> list:
        """``func`` over ``items``, in order, holding one of the store's ``concurrency`` slots for each, so the
        commits of this process together never work on more uploads at once. The first exception is raised once the
        items already started have finished; those not started yet are not."""

        def bounded(item):
            with self._slots:
                return func(item)

        if len(items) <= 1:
            return [bounded(item) for item in items]
        workers = min(self.concurrency, len(items))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="blob-store") as pool:
            futures = [pool.submit(bounded, item) for item in items]
            try:
                return [future.result() for future in futures]
            except BaseException:
                for future in futures:
                    future.cancel()
                raise

    def seal(self, upload: Upload) -> Verdict:
        """Copy the upload to its sealed key and check the sealed copy against what was declared: two calls, the copy
        and the read, which learns the size before reading anything."""
        staged, sealed = upload_key(upload.upload_id), sealed_key(upload.upload_id)
        if not self.copy(staged, sealed):
            return Verdict(upload, "nothing was uploaded")
        hashed = self.hash(sealed, upload.size)
        if hashed is None:
            return Verdict(upload, "nothing was uploaded")
        digest, read = hashed
        if read != upload.size:
            return Verdict(upload, f"{read} bytes were uploaded, {upload.size} were declared")
        if digest != upload.sha256:
            return Verdict(upload, "the bytes uploaded do not have the declared SHA-256")
        return Verdict(upload, None)

    def seal_all(self, uploads: Sequence[Upload]) -> list[Verdict]:
        return self._each(self.seal, uploads)

    def publish(self, upload: Upload, held: bool = False) -> bool:
        """Copy a sealed upload that passed ``seal`` to its blob key; True when this call wrote the blob. ``held``
        says the hub records the blob already (a ``blobs`` row of any holder): the copy is then made only when the
        object is missing. Otherwise it is made without asking first, since the key is the hash of verified bytes and
        a copy over an object left by an earlier commit writes the same bytes again."""
        key = blob_key(upload.sha256)
        if held and self.size(key) is not None:
            return False
        if not self.copy(sealed_key(upload.upload_id), key):
            raise BlobStoreUnavailable(f"the sealed copy of upload {upload.upload_id} disappeared before publishing")
        return True

    def publish_all(self, uploads: Sequence[Upload], held: frozenset[str] = frozenset()) -> list[bool]:
        """``publish`` each upload; ``held`` are the hashes the hub records already."""
        return self._each(lambda upload: self.publish(upload, upload.sha256 in held), uploads)

    def discard(self, upload_ids: Iterable[str]) -> None:
        """Delete the uploaded and the sealed object of each upload."""
        self.delete(key for upload_id in upload_ids for key in (upload_key(upload_id), sealed_key(upload_id)))

    def remove_stale_uploads(self, cutoff: datetime) -> int:
        """Delete every object under ``uploads/`` last written before ``cutoff``; how many there were."""
        stale = []
        try:
            for page in self._s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=UPLOAD_PREFIX):
                stale += [item["Key"] for item in page.get("Contents", []) if item["LastModified"] < cutoff]
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("ListObjectsV2", exc) from None
        self.delete(stale)
        return len(stale)

    # Multipart uploads: an archive of a graph source, sent in parts

    def create_multipart(self, key: str) -> str:
        """Start a multipart upload to ``key``; its upload id in the store."""
        response = self._call("CreateMultipartUpload", "create_multipart_upload", Key=key)
        if response is None:
            raise BlobStoreUnavailable("the blob store did not start a multipart upload")
        return str(response["UploadId"])

    def presign_part(self, key: str, multipart_id: str, number: int, size: int) -> str:
        """A PUT of exactly ``size`` bytes as part ``number`` of the multipart upload, working for UPLOAD_TTL."""
        params = {
            "Bucket": self.bucket,
            "Key": key,
            "UploadId": multipart_id,
            "PartNumber": number,
            "ContentLength": size,
        }
        return self._signer.generate_presigned_url(
            "upload_part", Params=params, ExpiresIn=int(UPLOAD_TTL.total_seconds())
        )

    def upload_part(self, key: str, multipart_id: str, number: int, body: BinaryIO, size: int) -> bool:
        """Send ``size`` bytes of ``body`` as part ``number`` of the multipart upload, as the hub's web relays a part
        a browser sent it; False when the multipart upload is gone."""
        response = self._call(
            "UploadPart",
            "upload_part",
            Key=key,
            UploadId=multipart_id,
            PartNumber=number,
            Body=body,
            ContentLength=size,
        )
        return response is not None

    def list_parts(self, key: str, multipart_id: str) -> dict[int, tuple[int, str]] | None:
        """{part number: (size, ETag)} of the parts the store has; None when the multipart upload does not exist."""
        parts: dict[int, tuple[int, str]] = {}
        marker = 0
        while True:
            response = self._call(
                "ListParts", "list_parts", Key=key, UploadId=multipart_id, PartNumberMarker=marker, MaxParts=1000
            )
            if response is None:
                return None
            for part in response.get("Parts", []):
                parts[int(part["PartNumber"])] = (int(part["Size"]), str(part["ETag"]))
            if not response.get("IsTruncated"):
                return parts
            marker = int(response["NextPartNumberMarker"])

    def complete_multipart(self, key: str, multipart_id: str, parts: Mapping[int, str]) -> bool:
        """Join the parts ({number: ETag}) into the object at ``key``; False when the multipart upload is gone."""
        listed = [{"PartNumber": number, "ETag": parts[number]} for number in sorted(parts)]
        response = self._call(
            "CompleteMultipartUpload",
            "complete_multipart_upload",
            Key=key,
            UploadId=multipart_id,
            MultipartUpload={"Parts": listed},
        )
        return response is not None

    def abort_multipart(self, key: str, multipart_id: str) -> None:
        """Abort the multipart upload and drop its parts; one that is gone already is not an error."""
        self._call("AbortMultipartUpload", "abort_multipart_upload", Key=key, UploadId=multipart_id)

    def list_multipart(self, prefix: str = ARCHIVE_PREFIX) -> list[tuple[str, str, datetime]]:
        """(key, multipart id, when it started) of every multipart upload in progress under ``prefix``."""
        found = []
        try:
            for page in self._s3.get_paginator("list_multipart_uploads").paginate(Bucket=self.bucket, Prefix=prefix):
                found += [(item["Key"], item["UploadId"], item["Initiated"]) for item in page.get("Uploads", [])]
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("ListMultipartUploads", exc) from None
        return found
