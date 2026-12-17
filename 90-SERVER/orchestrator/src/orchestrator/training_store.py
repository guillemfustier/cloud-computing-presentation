"""Read-only view of the training store (S3 API) for the API: progress, result, video and model
of a job. The learner writes them under <bucket>/<job_id>/ (93-TRAINING/trainer/learner.py):

  metrics.json         one row per iteration
  result.json          evaluation of the final policy
  video.mp4            a few episodes of the final policy
  policy/latest.json   {"version": k, "key": "policy/00000k.npz"}
"""
import json
import logging
import threading
import time

log = logging.getLogger(__name__)


class TrainingStore:
    """S3 client (boto3, imported only when training jobs are configured)."""

    def __init__(self, endpoint_url: str, bucket: str, access_key: str, secret_key: str, cache_s: float = 2.0):
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError

        self.bucket = bucket
        self.s3 = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="us-east-1",
            config=Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 2}),
        )
        self._errors = (BotoCoreError, ClientError)
        self.cache_s = cache_s
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self._errors as e:
            code = getattr(e, "response", {}).get("Error", {}).get("Code")
            if code not in ("NoSuchKey", "NoSuchBucket", "404"):
                log.warning("training store: %s: %s", key, e)
            return None

    def _json(self, key: str, cache: bool = True):
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if cache and hit and now - hit[0] < self.cache_s:
                return hit[1]
        raw = self.get(key)
        value = json.loads(raw) if raw else None
        with self._lock:
            self._cache[key] = (now, value)
        return value

    def metrics(self, job_id: str) -> list[dict] | None:
        return self._json(f"{job_id}/metrics.json")

    def result(self, job_id: str) -> dict | None:
        return self._json(f"{job_id}/result.json")

    def video(self, job_id: str) -> bytes | None:
        return self.get(f"{job_id}/video.mp4")

    def model(self, job_id: str) -> tuple[int, bytes] | None:
        latest = self._json(f"{job_id}/policy/latest.json", cache=False)
        if not latest:
            return None
        blob = self.get(f"{job_id}/{latest['key']}")
        return (latest["version"], blob) if blob else None


class MemoryTrainingStore:
    """For tests and the mock backend: what a learner would have written, kept in a dict."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put_json(self, key: str, value) -> None:
        self.objects[key] = json.dumps(value).encode()

    def get(self, key: str) -> bytes | None:
        return self.objects.get(key)

    def metrics(self, job_id: str):
        raw = self.get(f"{job_id}/metrics.json")
        return json.loads(raw) if raw else None

    def result(self, job_id: str):
        raw = self.get(f"{job_id}/result.json")
        return json.loads(raw) if raw else None

    def video(self, job_id: str):
        return self.get(f"{job_id}/video.mp4")

    def model(self, job_id: str):
        raw = self.get(f"{job_id}/policy/latest.json")
        if not raw:
            return None
        latest = json.loads(raw)
        blob = self.get(f"{job_id}/{latest['key']}")
        return (latest["version"], blob) if blob else None
