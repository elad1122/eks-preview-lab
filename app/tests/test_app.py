import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import storage  # noqa: E402
from app import create_app  # noqa: E402


class FakeS3:
    """Just enough of the boto3 S3 client for S3Storage."""

    def __init__(self, deny: bool = False):
        self.objects: dict[str, bytes] = {}
        self.deny = deny

    def _check(self):
        if self.deny:
            raise PermissionError("AccessDenied")

    def put_object(self, Bucket, Key, Body, ContentType):
        self._check()
        self.objects[Key] = Body

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        self._check()
        keys = sorted(k for k in self.objects if k.startswith(Prefix))[:MaxKeys]
        return {"Contents": [{"Key": k} for k in keys]} if keys else {}

    def get_object(self, Bucket, Key):
        self._check()
        return {"Body": io.BytesIO(self.objects[Key])}


def make_client(env=None, store=None):
    app = create_app(env=env or {}, store=store or storage.MemoryStorage())
    app.testing = True
    return app.test_client()


def test_index_shows_environment_and_commit():
    client = make_client({"ENV_NAME": "pr-42", "GIT_SHA": "abc1234", "POD_NAMESPACE": "pr-42"})
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "pr-42" in body and "abc1234" in body


def test_health_endpoints():
    client = make_client()
    assert client.get("/healthz").get_json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200


def test_base_path_prefixes_every_route():
    client = make_client({"BASE_PATH": "/pr-7/"})
    assert client.get("/pr-7/").status_code == 200
    assert client.get("/pr-7/healthz").status_code == 200
    assert client.get("/healthz").status_code == 404
    info = client.get("/pr-7/api/info").get_json()
    assert info["base_path"] == "/pr-7"


def test_base_path_without_leading_slash_is_normalized():
    client = make_client({"BASE_PATH": "pr-8"})
    assert client.get("/pr-8/healthz").status_code == 200


def test_form_post_redirects_under_base_path():
    client = make_client({"BASE_PATH": "/pr-9"})
    resp = client.post("/pr-9/notes", data={"text": "hello"})
    assert resp.status_code == 303
    assert resp.headers["Location"].endswith("/pr-9/")
    assert "hello" in client.get("/pr-9/").get_data(as_text=True)


def test_notes_are_escaped_in_html():
    client = make_client()
    client.post("/notes", data={"text": "<script>alert(1)</script>"})
    body = client.get("/").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


@pytest.mark.parametrize("text", ["", "   ", "x" * (storage.MAX_NOTE_LENGTH + 1)])
def test_invalid_notes_are_rejected(text):
    client = make_client()
    assert client.post("/notes", data={"text": text}).status_code == 400
    assert client.post("/api/notes", json={"text": text}).status_code == 400


def test_api_notes_roundtrip_newest_first():
    client = make_client()
    client.post("/api/notes", json={"text": "first"})
    client.post("/api/notes", json={"text": "second"})
    texts = [n["text"] for n in client.get("/api/notes").get_json()]
    assert texts[0] == "second" and "first" in texts


def test_s3_storage_roundtrip():
    s3 = FakeS3()
    store = storage.S3Storage("pr-1-bucket", s3)
    client = make_client({"NOTES_BUCKET": "pr-1-bucket"}, store=store)
    assert client.post("/api/notes", json={"text": "in s3"}).status_code == 201
    [key] = s3.objects
    assert key.startswith("notes/") and json.loads(s3.objects[key])["text"] == "in s3"
    info = client.get("/api/info").get_json()
    assert info["storage"] == {"kind": "s3", "location": "s3://pr-1-bucket", "ok": True, "detail": "ok"}


def test_s3_access_denied_is_visible_not_fatal():
    store = storage.S3Storage("pr-2-bucket", FakeS3(deny=True))
    client = make_client(store=store)
    page = client.get("/")
    assert page.status_code == 200
    assert "AccessDenied" in page.get_data(as_text=True)
    assert client.get("/readyz").status_code == 200  # readiness doesn't depend on S3
    assert client.post("/notes", data={"text": "x"}).status_code == 502


def test_security_headers_present():
    resp = make_client().get("/")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
