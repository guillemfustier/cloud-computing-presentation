"""Where the learner and the actors exchange everything: an object store (S3 API, MinIO here)
or a local folder for tests. They never talk to each other directly, so they can run on
different machines, start and stop in any order, and keep the sessions isolated.

STORE=s3://bucket/prefix   (S3_ENDPOINT_URL, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY)
STORE=file:///some/folder
"""
from __future__ import annotations  # the classes have a method called list

import json
import os
from pathlib import Path
from urllib.parse import urlparse


class LocalStore:
    def __init__(self, root: str):
        self.root = Path(root)

    def ensure_bucket(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, data: bytes) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)  # readers never see half a file, as with S3

    def get(self, key: str) -> bytes | None:
        try:
            return (self.root / key).read_bytes()
        except FileNotFoundError:
            return None

    def list(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.is_dir():
            return []
        return sorted(str(p.relative_to(self.root)) for p in base.rglob("*") if p.is_file() and not p.name.endswith(".tmp"))

    def delete(self, keys: list[str]) -> None:
        for k in keys:
            (self.root / k).unlink(missing_ok=True)


class S3Store:
    def __init__(self, bucket: str, prefix: str):
        import boto3
        from botocore.config import Config

        self.bucket, self.prefix = bucket, prefix.strip("/")
        self.s3 = boto3.client(
            "s3",
            endpoint_url=os.environ.get("S3_ENDPOINT_URL"),
            config=Config(retries={"max_attempts": 10, "mode": "standard"}),
        )
        from botocore.exceptions import ClientError

        self._client_error = ClientError

    def ensure_bucket(self, wait_s: float = 60) -> None:
        """Create the bucket if it does not exist, waiting for the store to come up."""
        import time

        from botocore.exceptions import EndpointConnectionError

        deadline = time.monotonic() + wait_s
        while True:
            try:
                self.s3.head_bucket(Bucket=self.bucket)
                return
            except self._client_error as e:
                if e.response["Error"]["Code"] not in ("404", "NoSuchBucket", "NotFound"):
                    raise
                self.s3.create_bucket(Bucket=self.bucket)
                return
            except EndpointConnectionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)

    def _k(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, key: str, data: bytes) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self._k(key), Body=data)

    def get(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=self._k(key))["Body"].read()
        except self._client_error as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "NoSuchBucket", "404"):  # nothing published yet
                return None
            raise

    def list(self, prefix: str) -> list[str]:
        out, cut = [], len(self.prefix) + 1 if self.prefix else 0
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self._k(prefix)):
            out += [o["Key"][cut:] for o in page.get("Contents", [])]
        return sorted(out)

    def delete(self, keys: list[str]) -> None:
        for i in range(0, len(keys), 1000):
            chunk = [{"Key": self._k(k)} for k in keys[i : i + 1000]]
            if chunk:
                self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": chunk, "Quiet": True})


def open_store(url: str | None = None):
    u = urlparse(url or os.environ["STORE"])
    if u.scheme == "file":
        return LocalStore(u.path)
    if u.scheme == "s3":
        return S3Store(u.netloc, u.path)
    raise ValueError(f"STORE must be s3://bucket/prefix or file:///folder, not {url!r}")


def put_json(store, key: str, value) -> None:
    store.put(key, json.dumps(value).encode())


def get_json(store, key: str):
    raw = store.get(key)
    return None if raw is None else json.loads(raw)
