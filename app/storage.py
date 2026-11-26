"""Where notes are kept: S3 in an environment with a bucket, memory otherwise."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

MAX_NOTE_LENGTH = 280
MAX_NOTES_SHOWN = 20


@dataclass(frozen=True)
class Note:
    id: str
    text: str
    created_at: str  # ISO 8601, UTC


def _new_note(text: str) -> Note:
    now = datetime.now(timezone.utc)
    # Keys sort newest-first when listed: an inverted timestamp prefix.
    inverted = 10**13 - int(now.timestamp() * 1000)
    return Note(id=f"{inverted:013d}-{uuid.uuid4().hex[:8]}", text=text, created_at=now.isoformat(timespec="seconds"))


def validate(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ValueError("Note can't be empty.")
    if len(text) > MAX_NOTE_LENGTH:
        raise ValueError(f"Note is longer than {MAX_NOTE_LENGTH} characters.")
    return text


class MemoryStorage:
    """Used locally and when no bucket is configured. Data is lost on restart."""

    kind = "memory"

    def __init__(self) -> None:
        self._notes: list[Note] = []
        self._lock = threading.Lock()

    def describe(self) -> str:
        return "in-memory (no bucket configured)"

    def check(self) -> tuple[bool, str]:
        return True, "ok"

    def add(self, text: str) -> Note:
        note = _new_note(validate(text))
        with self._lock:
            self._notes.insert(0, note)
        return note

    def list(self) -> list[Note]:
        with self._lock:
            return list(self._notes[:MAX_NOTES_SHOWN])


class S3Storage:
    """One JSON object per note under `notes/`. Access comes from EKS Pod Identity."""

    kind = "s3"
    prefix = "notes/"

    def __init__(self, bucket: str, client) -> None:
        self.bucket = bucket
        self._s3 = client

    def describe(self) -> str:
        return f"s3://{self.bucket}"

    def check(self) -> tuple[bool, str]:
        """Proves the pod's IAM role can reach the bucket (ListBucket on this bucket only)."""
        try:
            self._s3.list_objects_v2(Bucket=self.bucket, Prefix=self.prefix, MaxKeys=1)
            return True, "ok"
        except Exception as exc:  # noqa: BLE001 - surface any AWS/auth error on the page
            return False, f"{type(exc).__name__}: {exc}"

    def add(self, text: str) -> Note:
        note = _new_note(validate(text))
        self._s3.put_object(
            Bucket=self.bucket,
            Key=f"{self.prefix}{note.id}.json",
            Body=json.dumps(note.__dict__).encode(),
            ContentType="application/json",
        )
        return note

    def list(self) -> list[Note]:
        resp = self._s3.list_objects_v2(Bucket=self.bucket, Prefix=self.prefix, MaxKeys=MAX_NOTES_SHOWN)
        notes = []
        for obj in resp.get("Contents", []):
            body = self._s3.get_object(Bucket=self.bucket, Key=obj["Key"])["Body"].read()
            notes.append(Note(**json.loads(body)))
        return notes


def from_env(bucket: str | None, region: str | None):
    if not bucket:
        return MemoryStorage()
    import boto3  # imported lazily so local runs and tests don't need AWS

    return S3Storage(bucket, boto3.client("s3", region_name=region))
