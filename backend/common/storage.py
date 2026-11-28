"""Private, immutable object storage primitives for later T08 evidence services.

Only services that have already authorized a tenant/case should call this module.
It does not expose URLs, choose a backend from settings, or make an evidence row usable.
"""

import base64
import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import boto3
from botocore.exceptions import BotoCoreError, ClientError

MAX_OBJECT_BYTES = 5 * 1024 * 1024
_KEY = re.compile(r"objects/[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class StorageError(Exception):
    """An object could not be stored or read; no storage path or credentials are exposed."""


class MissingObject(StorageError):
    """The referenced object does not exist."""


class UnsafeObjectKey(StorageError):
    """The key does not match the adapter-owned private namespace."""


class ObjectMismatch(StorageError):
    """Stored bytes or metadata differ from the recorded reference."""


@dataclass(frozen=True)
class StoredObject:
    """Persist these fields with a pending evidence record; verify before accepting it."""

    key: str
    size: int
    sha256: str
    version_id: str | None = None


class ObjectStorage(Protocol):
    def write(self, data: bytes) -> StoredObject: ...

    def read(self, reference: StoredObject) -> bytes: ...

    def verify(self, reference: StoredObject) -> None: ...


def _new_key() -> str:
    return f"objects/{uuid.uuid4().hex}"


def _validate(reference: StoredObject) -> None:
    if not isinstance(reference.key, str) or not _KEY.fullmatch(reference.key):
        raise UnsafeObjectKey("Invalid private object key.")
    if (
        not isinstance(reference.size, int)
        or isinstance(reference.size, bool)
        or not 0 <= reference.size <= MAX_OBJECT_BYTES
    ):
        raise ObjectMismatch("Invalid recorded object size.")
    if not isinstance(reference.sha256, str) or not _SHA256.fullmatch(reference.sha256):
        raise ObjectMismatch("Invalid recorded object checksum.")


def validate_reference(reference: StoredObject) -> None:
    """Validate metadata before persisting a private object reference."""
    if not isinstance(reference, StoredObject):
        raise ObjectMismatch("Invalid stored object reference.")
    _validate(reference)
    if reference.version_id is not None and (
        not isinstance(reference.version_id, str) or not 0 < len(reference.version_id) <= 255
    ):
        raise ObjectMismatch("Invalid stored object version.")


def _reference(key: str, data: bytes, version_id: str | None = None) -> StoredObject:
    if not isinstance(data, bytes) or len(data) > MAX_OBJECT_BYTES:
        raise StorageError("Object must be bytes within the 5 MiB limit.")
    return StoredObject(key, len(data), hashlib.sha256(data).hexdigest(), version_id)


def _check_bytes(reference: StoredObject, data: bytes) -> None:
    if len(data) != reference.size or hashlib.sha256(data).hexdigest() != reference.sha256:
        raise ObjectMismatch("Stored object failed size or checksum verification.")


class LocalStorage:
    """Local-development adapter. Root should be a private, dedicated directory."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        (self.root / "objects").mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, reference: StoredObject) -> Path:
        _validate(reference)
        path = self.root / reference.key
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise UnsafeObjectKey("Invalid private object key.")
        return path

    def write(self, data: bytes) -> StoredObject:
        reference = _reference(_new_key(), data)
        path = self._path(reference)
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            descriptor = os.open(path, flags, 0o600)
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(data)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            try:
                self.verify(reference)
            except StorageError:
                path.unlink(missing_ok=True)
                raise
        except OSError as exc:
            raise StorageError("Local object write failed.") from exc
        return reference

    def read(self, reference: StoredObject) -> bytes:
        path = self._path(reference)
        try:
            with path.open("rb") as source:
                data = source.read(MAX_OBJECT_BYTES + 1)
        except FileNotFoundError as exc:
            raise MissingObject("Stored object is missing.") from exc
        except OSError as exc:
            raise StorageError("Local object read failed.") from exc
        _check_bytes(reference, data)
        return data

    def verify(self, reference: StoredObject) -> None:
        self.read(reference)

    def delete(self, reference: StoredObject) -> None:
        """Remove a quarantined object if recording its pending row fails."""
        path = self._path(reference)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError("Local object cleanup failed.") from exc


class S3Storage:
    """S3 adapter. The injected client may be a boto3 client or a fake for tests."""

    def __init__(self, bucket: str, client):
        if not bucket or not isinstance(bucket, str):
            raise ValueError("A private S3 bucket name is required.")
        self.bucket = bucket
        self.client = client

    @classmethod
    def from_boto3(cls, bucket: str) -> "S3Storage":
        """Production wiring can opt in explicitly; constructing a test adapter never loads credentials."""
        return cls(bucket, boto3.client("s3"))

    def write(self, data: bytes) -> StoredObject:
        reference = _reference(_new_key(), data)
        try:
            result = self.client.put_object(
                Bucket=self.bucket,
                Key=reference.key,
                Body=data,
                ContentLength=reference.size,
                Metadata={"sha256": reference.sha256},
                ChecksumSHA256=base64.b64encode(hashlib.sha256(data).digest()).decode("ascii"),
                ServerSideEncryption="AES256",
                IfNoneMatch="*",
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            raise StorageError("S3 object write failed.") from exc
        reference = StoredObject(reference.key, reference.size, reference.sha256, result.get("VersionId"))
        self.verify(reference)
        return reference

    def read(self, reference: StoredObject) -> bytes:
        _validate(reference)
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=reference.key)
            with result["Body"] as body:
                data = body.read(MAX_OBJECT_BYTES + 1)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"NoSuchKey", "NotFound", "404"}:
                raise MissingObject("Stored object is missing.") from exc
            raise StorageError("S3 object read failed.") from exc
        except (BotoCoreError, OSError) as exc:
            raise StorageError("S3 object read failed.") from exc
        if (
            result.get("ContentLength") != reference.size
            or result.get("Metadata", {}).get("sha256") != reference.sha256
        ):
            raise ObjectMismatch("Stored object metadata differs from its reference.")
        if reference.version_id and result.get("VersionId") != reference.version_id:
            raise ObjectMismatch("Stored object version differs from its reference.")
        _check_bytes(reference, data)
        return data

    def verify(self, reference: StoredObject) -> None:
        self.read(reference)
