"""The blob store: content-addressed objects in a private bucket on R2 or any other S3 API.

docs/hub.md, section Blob store, describes the keys, uploads, retries and the two endpoints."""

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

REGION = "auto"  # SigV4 signs a region; R2 ignores it and Cloudflare documents auto
BLOB_PREFIX = "blobs/sha256/"
UPLOAD_PREFIX = "uploads/"
SEALED_SUFFIX = ".sealed"
UPLOAD_TTL = timedelta(minutes=15)
GET_TTL = timedelta(minutes=5)
MAX_GET_TTL = timedelta(minutes=15)
ATTACHMENT_NAME = re.compile(r"[A-Za-z0-9._-]{1,200}")
STALE_AFTER = timedelta(hours=24)
MiB = 1024 * 1024
KIND_LIMITS = {
    "skill-bundle": 10 * MiB,
    "kg-log": 256 * MiB,
    "kg-blob": 64 * MiB,
    "run-log": 64 * MiB,
    "run-diff": 8 * MiB,
    "transcript": 48 * MiB,
    outputs.KIND: outputs.MAX_FILE_BYTES,
    attachments.KIND: attachments.MAX_FILE_BYTES,
    PLUGIN_KIND: MAX_PLUGIN_BUNDLE,
    "browser-profile": 64 * MiB,
}
HUB_ONLY_KINDS = frozenset({"browser-profile"})
UPLOAD_KINDS = tuple(kind for kind in KIND_LIMITS if kind not in HUB_ONLY_KINDS)
SHA256 = re.compile(r"[0-9a-f]{64}")
CHUNK = 1 * MiB
ATTEMPTS = 4
READ_ATTEMPTS = 3
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 60.0
HEALTH_TIMEOUT = 3.0
PARALLEL = 16
DEFAULT_CONCURRENCY = DEFAULT_BLOB_CONCURRENCY
MAX_CONCURRENCY = MAX_BLOB_CONCURRENCY
DELETE_BATCH = 1000  # the most keys DeleteObjects takes
ARCHIVE_PREFIX = "kg-archives/"
ITEMS_SUFFIX = ".items.jsonl.gz"
PLUGIN_FILES_PREFIX = "plugin-files/"
PLUGIN_FILE_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
PART_SIZE = 64 * MiB  # one part of an archive's multipart upload, below the 100 MB a proxy such as Cloudflare takes
MAX_PARTS = 10_000  # the most parts S3 takes in one multipart upload


class BlobStoreUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Upload:
    upload_id: str
    sha256: str
    size: int
    kind: str


@dataclass(frozen=True)
class Verdict:
    upload: Upload
    problem: str | None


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
    return object_key + ITEMS_SUFFIX


def plugin_folder(plugin: str, project: str) -> str:
    for part in (plugin, project):
        if not PLUGIN_FILE_PART.fullmatch(part):
            raise ValueError(f"not a part of a plugin's folder: {part!r}")
    return f"{PLUGIN_FILES_PREFIX}{plugin}/{project}/"


def plugin_file_key(plugin: str, project: str, name: str) -> str:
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
    code = exc.response.get("Error", {}).get("Code")
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in ("NoSuchKey", "NoSuchUpload", "NotFound", "404") or (status == 404 and code != "NoSuchBucket")


class _CutOff(Exception):
    def __init__(self, error: Exception):
        super().__init__(str(error))
        self.error = error


READ_RETRY = RetryPolicy(Exponential(0.5, 60.0), tries=READ_ATTEMPTS, retry_on=(_CutOff,))


def _read_again(cut: BaseException, seconds: float) -> None:
    error = cut.error if isinstance(cut, _CutOff) else Exception(str(cut))
    log.info("reading a blob was cut off; reading it again", extra={"error": _error_code(error)})


def _read(once: Callable[[], _T]) -> _T:
    try:
        return READ_RETRY.call(once, retrying=_read_again)
    except _CutOff as cut:
        raise _unavailable("GetObject", cut.error) from None


def _unavailable(operation: str, exc: Exception) -> BlobStoreUnavailable:
    code = _error_code(exc)
    log.warning("blob store call failed", extra={"operation": operation, "error": code})
    return BlobStoreUnavailable(f"the blob store did not complete {operation} ({code})")


class BlobStore:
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
        self.endpoint = endpoint
        self.internal_endpoint = internal_endpoint or endpoint
        self.bucket = bucket
        self.region = region
        self.concurrency = concurrency
        self.batch_delete = batch_delete
        self._slots = threading.BoundedSemaphore(concurrency)
        session = boto3.session.Session()
        common = {
            "signature_version": "s3v4",
            "s3": {"addressing_style": addressing_style},
            # R2, GCS, B2 and older MinIO and SeaweedFS refuse checksums boto3 >= 1.36 sends by default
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
            max_pool_connections=concurrency + PARALLEL,
        )
        self._probe = client(
            self.internal_endpoint,
            connect_timeout=HEALTH_TIMEOUT,
            read_timeout=HEALTH_TIMEOUT,
            retries={"mode": "standard", "total_max_attempts": 1},
        )
        self._signer = self._s3 if self.internal_endpoint == endpoint else client(endpoint)

    def __repr__(self) -> str:  # the key pair stays out of tracebacks and debug output
        return f"BlobStore(endpoint={self.endpoint!r}, bucket={self.bucket!r})"

    def close(self) -> None:
        self._s3.close()
        self._probe.close()
        if self._signer is not self._s3:
            self._signer.close()

    @classmethod
    def from_config(cls, config: HubConfig) -> BlobStore | None:
        if config.blob_store_missing():
            return None
        settings = {name: getattr(config, name) for name in BLOB_STORE_FIELDS}
        return cls.from_settings(settings, concurrency=config.blob_concurrency)

    @classmethod
    def from_settings(cls, settings: Mapping, *, concurrency: int = DEFAULT_CONCURRENCY) -> BlobStore | None:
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
        try:
            return getattr(self._s3, method)(Bucket=self.bucket, **params)
        except ClientError as exc:
            if _missing(exc):
                return None
            raise _unavailable(operation, exc) from None
        except ParamValidationError:
            raise
        except BotoCoreError as exc:
            raise _unavailable(operation, exc) from None

    def check(self) -> None:
        try:
            self._probe.head_bucket(Bucket=self.bucket)
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("HeadBucket", exc) from None

    def ensure_bucket(self) -> bool:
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
        try:
            await asyncio.wait_for(asyncio.to_thread(self.check), HEALTH_TIMEOUT + 1)
        except (BlobStoreUnavailable, TimeoutError):
            return "unavailable"
        return "ok"

    def presign_put(self, upload_id: str, size: int) -> str:
        params = {"Bucket": self.bucket, "Key": upload_key(upload_id), "ContentLength": size}
        return self._signer.generate_presigned_url(
            "put_object", Params=params, ExpiresIn=int(UPLOAD_TTL.total_seconds())
        )

    def presign_get(self, sha256: str, expires: timedelta = GET_TTL, *, filename: str | None = None) -> str:
        if not timedelta(seconds=1) <= expires <= MAX_GET_TTL:
            raise ValueError(f"a presigned GET works between 1 second and {MAX_GET_TTL}, not {expires}")
        params = {"Bucket": self.bucket, "Key": blob_key(sha256)}
        if filename is not None:
            if not ATTACHMENT_NAME.fullmatch(filename):
                raise ValueError(f"an attachment name is 1 to 200 of [A-Za-z0-9._-], not {filename!r}")
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'
        return self._signer.generate_presigned_url("get_object", Params=params, ExpiresIn=int(expires.total_seconds()))

    def size(self, key: str) -> int | None:
        head = self._call("HeadObject", "head_object", Key=key)
        return None if head is None else int(head["ContentLength"])

    def has_blob(self, sha256: str) -> bool:
        return self.size(blob_key(sha256)) is not None

    def hash(self, key: str, limit: int) -> tuple[str, int] | None:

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
                    if read > limit:
                        break
                    digest.update(chunk)
                return digest.hexdigest(), read
            except (BotoCoreError, OSError) as exc:
                raise _CutOff(exc) from None
            finally:
                body.close()

        return _read(once)

    def fetch(self, key: str, sink: BinaryIO, limit: int) -> tuple[str, int] | None:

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
                    if read > limit:
                        break
                    digest.update(chunk)
                    sink.write(chunk)
                return digest.hexdigest(), read
            # Not every OSError: one from writing to ``sink`` (a full disk) is the caller's, not the store's.
            except (BotoCoreError, ConnectionError, TimeoutError) as exc:
                raise _CutOff(exc) from None
            finally:
                body.close()

        return _read(once)

    def open_range(self, sha256: str, first: int | None = None, last: int | None = None):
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
        size = path.stat().st_size
        with open(path, "rb") as handle:
            self._call("PutObject", "put_object", Key=key, Body=handle, ContentLength=size)
        if self.size(key) != size:
            raise BlobStoreUnavailable(f"object {key} does not have its {size} bytes after it was written")

    def copy(self, source: str, target: str) -> bool:
        source_ref = {"Bucket": self.bucket, "Key": source}
        return self._call("CopyObject", "copy_object", Key=target, CopySource=source_ref) is not None

    def delete(self, keys: Iterable[str]) -> None:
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
        try:
            for page in self._s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
                for item in page.get("Contents", []):
                    yield item["Key"], int(item["Size"])
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("ListObjectsV2", exc) from None

    def blobs(self) -> Iterator[tuple[str, int]]:
        for key, size in self.list_keys(BLOB_PREFIX):
            sha256 = key.removeprefix(BLOB_PREFIX)
            if SHA256.fullmatch(sha256):
                yield sha256, size

    def _each(self, func: Callable, items: Sequence) -> list:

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
        key = blob_key(upload.sha256)
        if held and self.size(key) is not None:
            return False
        if not self.copy(sealed_key(upload.upload_id), key):
            raise BlobStoreUnavailable(f"the sealed copy of upload {upload.upload_id} disappeared before publishing")
        return True

    def publish_all(self, uploads: Sequence[Upload], held: frozenset[str] = frozenset()) -> list[bool]:
        return self._each(lambda upload: self.publish(upload, upload.sha256 in held), uploads)

    def discard(self, upload_ids: Iterable[str]) -> None:
        self.delete(key for upload_id in upload_ids for key in (upload_key(upload_id), sealed_key(upload_id)))

    def remove_stale_uploads(self, cutoff: datetime) -> int:
        stale = []
        try:
            for page in self._s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=UPLOAD_PREFIX):
                stale += [item["Key"] for item in page.get("Contents", []) if item["LastModified"] < cutoff]
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("ListObjectsV2", exc) from None
        self.delete(stale)
        return len(stale)

    def create_multipart(self, key: str) -> str:
        response = self._call("CreateMultipartUpload", "create_multipart_upload", Key=key)
        if response is None:
            raise BlobStoreUnavailable("the blob store did not start a multipart upload")
        return str(response["UploadId"])

    def presign_part(self, key: str, multipart_id: str, number: int, size: int) -> str:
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
        self._call("AbortMultipartUpload", "abort_multipart_upload", Key=key, UploadId=multipart_id)

    def list_multipart(self, prefix: str = ARCHIVE_PREFIX) -> list[tuple[str, str, datetime]]:
        found = []
        try:
            for page in self._s3.get_paginator("list_multipart_uploads").paginate(Bucket=self.bucket, Prefix=prefix):
                found += [(item["Key"], item["UploadId"], item["Initiated"]) for item in page.get("Uploads", [])]
        except (ClientError, BotoCoreError) as exc:
            raise _unavailable("ListMultipartUploads", exc) from None
        return found
