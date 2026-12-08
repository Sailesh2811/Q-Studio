"""Object storage for large run results.

A run result above ``QSTUDIO_RESULT_INLINE_MAX`` bytes (default 1 MiB) is
stored as an object and the run row keeps only its key. Two stores:

* ``LocalObjectStore`` (default) — files under ``QSTUDIO_OBJECTS_DIR`` or
  ``~/.qstudio/objects``;
* ``S3ObjectStore`` — any S3-compatible service (the docker-compose platform
  runs one) when ``QSTUDIO_S3_ENDPOINT`` and ``QSTUDIO_S3_BUCKET`` are set,
  with ``QSTUDIO_S3_ACCESS_KEY`` / ``QSTUDIO_S3_SECRET_KEY``;
* with ``features.storage`` on and an endpoint set, Storage's system bucket
  (``platform/services/storage/objectstore.py``), reading through to the
  store above for objects not migrated yet (``QSTUDIO_OBJECTS=previous``
  keeps the store above).
"""

from __future__ import annotations

import qstudio_config
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any, Protocol

DEFAULT_INLINE_MAX = 1024 * 1024
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,500}$")


def inline_max() -> int:
    return int(qstudio_config.environ.get("QSTUDIO_RESULT_INLINE_MAX", DEFAULT_INLINE_MAX))


def _check(key: str) -> str:
    if not _KEY.match(key) or ".." in key:
        raise ValueError(f"invalid object key {key!r}")
    return key


class ObjectStore(Protocol):
    kind: str

    def put(self, key: str, data: bytes, content_type: str = "application/json") -> None: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    # Large objects (datasets, artifacts): streamed, never held in memory whole.
    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None: ...

    def open(self, key: str) -> IO[bytes]: ...

    def size(self, key: str) -> int | None: ...

    def keys(self, prefix: str) -> Iterator[str]: ...

    def presign(self, key: str, ttl_s: int, filename: str) -> str | None:
        """A time-limited download URL served by the store itself, or None (the API signs its own)."""
        ...


class LocalObjectStore:
    kind = "local"

    def __init__(self, root: str | None = None) -> None:
        self.root = Path(root or qstudio_config.environ.get("QSTUDIO_OBJECTS_DIR") or Path.home() / ".qstudio" / "objects")
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / _check(key)

    def put(self, key: str, data: bytes, content_type: str = "application/json") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        shutil.copyfile(path, tmp)
        tmp.replace(dest)

    def open(self, key: str) -> IO[bytes]:
        return self._path(key).open("rb")

    def size(self, key: str) -> int | None:
        path = self._path(key)
        return path.stat().st_size if path.is_file() else None

    def keys(self, prefix: str) -> Iterator[str]:
        base = self._path(prefix.rstrip("/"))
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                if p.is_file() and not p.name.endswith(".tmp"):
                    yield p.relative_to(self.root).as_posix()

    def presign(self, key: str, ttl_s: int, filename: str) -> str | None:
        return None


def addressing_style() -> str:
    """``QSTUDIO_S3_ADDRESSING``: path (default; RustFS, MinIO, older Railway buckets) or virtual (Railway buckets)."""
    style = (qstudio_config.environ.get("QSTUDIO_S3_ADDRESSING") or "path").strip().lower()
    if style not in ("path", "virtual", "auto"):
        raise ValueError(f"QSTUDIO_S3_ADDRESSING must be path, virtual or auto (got {style!r})")
    return style


#: Seconds to open a connection to the bucket, and to wait for a read (Phase 2.5 M5).
S3_CONNECT_TIMEOUT_S = 5
S3_READ_TIMEOUT_S = 60


class S3ObjectStore:
    kind = "s3"

    def __init__(self, endpoint: str, bucket: str, access_key: str | None, secret_key: str | None, region: str = "us-east-1") -> None:
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self.client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            # Timeouts on every call (botocore's defaults are 60 s each) and bounded retries: "standard" mode
            # retries throttling and transient errors only, with exponential backoff and jitter (Phase 2.5 M5).
            config=Config(
                s3={"addressing_style": addressing_style()},
                connect_timeout=S3_CONNECT_TIMEOUT_S,
                read_timeout=S3_READ_TIMEOUT_S,
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )
        try:
            self.client.head_bucket(Bucket=bucket)
        except Exception:
            self.client.create_bucket(Bucket=bucket)

    def put(self, key: str, data: bytes, content_type: str = "application/json") -> None:
        self.client.put_object(Bucket=self.bucket, Key=_check(key), Body=data, ContentType=content_type)

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=_check(key))["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=_check(key))

    def put_file(self, key: str, path: Path, content_type: str = "application/octet-stream") -> None:
        self.client.upload_file(str(path), self.bucket, _check(key), ExtraArgs={"ContentType": content_type})

    def open(self, key: str) -> IO[bytes]:
        body: IO[bytes] = self.client.get_object(Bucket=self.bucket, Key=_check(key))["Body"]
        return body

    def size(self, key: str) -> int | None:
        try:
            return int(self.client.head_object(Bucket=self.bucket, Key=_check(key))["ContentLength"])
        except Exception:
            return None

    def keys(self, prefix: str) -> Iterator[str]:
        pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=_check(prefix))
        for page in pages:
            for obj in page.get("Contents", []):
                yield str(obj["Key"])

    def presign(self, key: str, ttl_s: int, filename: str) -> str | None:
        url: str = self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": _check(key), "ResponseContentDisposition": f'attachment; filename="{filename}"'},
            ExpiresIn=ttl_s,
        )
        return url


def open_objects() -> ObjectStore:
    endpoint = qstudio_config.environ.get("QSTUDIO_S3_ENDPOINT")
    bucket = qstudio_config.environ.get("QSTUDIO_S3_BUCKET")
    if endpoint and bucket:
        previous: ObjectStore = S3ObjectStore(endpoint, bucket, qstudio_config.environ.get("QSTUDIO_S3_ACCESS_KEY"), qstudio_config.environ.get("QSTUDIO_S3_SECRET_KEY"), qstudio_config.environ.get("QSTUDIO_S3_REGION", "us-east-1"))
    else:
        previous = LocalObjectStore()
    return previous


