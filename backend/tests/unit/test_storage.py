"""Storage contracts use only a temporary directory and an in-memory S3 fake."""

import hashlib
import io
import uuid
from dataclasses import replace

import pytest
from botocore.exceptions import ClientError

from common import storage


def client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "synthetic failure"}}, "SyntheticS3")


class FakeS3:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, dict[str, str], str]] = {}
        self.put_args: dict | None = None
        self.fail_put = False
        self.fail_get = False

    def put_object(self, **kwargs):
        self.put_args = kwargs
        if self.fail_put:
            raise client_error("AccessDenied")
        key = kwargs["Key"]
        if key in self.objects:
            raise client_error("PreconditionFailed")
        self.objects[key] = (kwargs["Body"], kwargs["Metadata"], "synthetic-version-1")
        return {"VersionId": "synthetic-version-1"}

    def get_object(self, **kwargs):
        if self.fail_get:
            raise client_error("AccessDenied")
        try:
            data, metadata, version = self.objects[kwargs["Key"]]
        except KeyError as exc:
            raise client_error("NoSuchKey") from exc
        return {
            "Body": io.BytesIO(data),
            "ContentLength": len(data),
            "Metadata": metadata,
            "VersionId": version,
        }


@pytest.fixture(params=["local", "s3"])
def adapter(request, tmp_path):
    if request.param == "local":
        return storage.LocalStorage(tmp_path / "private")
    return storage.S3Storage("synthetic-private-bucket", FakeS3())


def test_write_read_and_verify_return_evidence_reference(adapter):
    payload = b"synthetic sanitized image bytes"
    reference = adapter.write(payload)

    assert reference.key.startswith("objects/")
    assert len(reference.key) == len("objects/") + 32
    assert reference.size == len(payload)
    assert reference.sha256 == hashlib.sha256(payload).hexdigest()
    assert adapter.read(reference) == payload
    assert adapter.verify(reference) is None
    if isinstance(adapter, storage.S3Storage):
        assert reference.version_id == "synthetic-version-1"
        assert adapter.client.put_args["IfNoneMatch"] == "*"
        assert adapter.client.put_args["ServerSideEncryption"] == "AES256"
        assert "ACL" not in adapter.client.put_args
    else:
        assert reference.version_id is None


def test_missing_object_has_a_clear_error(adapter):
    reference = adapter.write(b"synthetic")
    if isinstance(adapter, storage.S3Storage):
        del adapter.client.objects[reference.key]
    else:
        (adapter.root / reference.key).unlink()
    with pytest.raises(storage.MissingObject, match="missing"):
        adapter.read(reference)


@pytest.mark.parametrize(
    "key", ["../outside", "/absolute", "objects/../outside", "objects/not-a-uuid", "objects\\evil"]
)
def test_unsafe_keys_are_rejected_before_access(adapter, key):
    reference = replace(adapter.write(b"synthetic"), key=key)
    with pytest.raises(storage.UnsafeObjectKey):
        adapter.read(reference)


def test_corrupt_or_replaced_object_is_not_verified(adapter):
    reference = adapter.write(b"synthetic")
    if isinstance(adapter, storage.S3Storage):
        _, metadata, version = adapter.client.objects[reference.key]
        adapter.client.objects[reference.key] = (b"tampered!", metadata, version)
    else:
        (adapter.root / reference.key).write_bytes(b"tampered!")
    with pytest.raises(storage.ObjectMismatch):
        adapter.verify(reference)


def test_immutable_key_cannot_be_overwritten(adapter, monkeypatch):
    monkeypatch.setattr(storage.uuid, "uuid4", lambda: uuid.UUID(int=1))
    first = adapter.write(b"first")
    with pytest.raises(storage.StorageError):
        adapter.write(b"second")
    assert adapter.read(first) == b"first"


def test_s3_client_failures_do_not_become_missing_objects():
    fake = FakeS3()
    adapter = storage.S3Storage("synthetic-private-bucket", fake)
    fake.fail_put = True
    with pytest.raises(storage.StorageError, match="write"):
        adapter.write(b"synthetic")
    fake.fail_put = False
    reference = adapter.write(b"synthetic")
    fake.fail_get = True
    with pytest.raises(storage.StorageError, match="read"):
        adapter.read(reference)


def test_s3_write_is_not_accepted_if_read_back_fails():
    fake = FakeS3()
    fake.fail_get = True
    adapter = storage.S3Storage("synthetic-private-bucket", fake)
    with pytest.raises(storage.StorageError, match="read"):
        adapter.write(b"synthetic")


def test_s3_version_change_is_detected():
    fake = FakeS3()
    adapter = storage.S3Storage("synthetic-private-bucket", fake)
    reference = adapter.write(b"synthetic")
    data, metadata, _ = fake.objects[reference.key]
    fake.objects[reference.key] = (data, metadata, "synthetic-version-2")
    with pytest.raises(storage.ObjectMismatch, match="version"):
        adapter.verify(reference)


def test_local_write_failure_is_reported(tmp_path, monkeypatch):
    adapter = storage.LocalStorage(tmp_path / "private")

    def deny(*args, **kwargs):
        raise PermissionError("synthetic denial")

    monkeypatch.setattr(storage.os, "open", deny)
    with pytest.raises(storage.StorageError, match="write"):
        adapter.write(b"synthetic")


def test_limit_and_recorded_metadata_are_checked(adapter):
    with pytest.raises(storage.StorageError, match="5 MiB"):
        adapter.write(b"x" * (storage.MAX_OBJECT_BYTES + 1))
    reference = adapter.write(b"synthetic")
    with pytest.raises(storage.ObjectMismatch):
        adapter.verify(replace(reference, sha256="0" * 64))
    with pytest.raises(storage.ObjectMismatch):
        adapter.verify(replace(reference, size=reference.size + 1))
