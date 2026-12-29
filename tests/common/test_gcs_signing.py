"""Signed URLs with the credentials Cloud Run provides.

Runs Google's libraries unmodified against a local imitation of the metadata
server and the IAM signBlob API: a fake bucket cannot show whether the
credentials are able to sign.
"""

import base64
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.env import BACKEND_DIR, BASE_ENV

RUNTIME_ACCOUNT = "api-runtime@project.iam.gserviceaccount.com"
SIGNATURE = b"signature-from-iam"

PROBE = """
import asyncio
import json
import sys

import requests

send = requests.Session.request


def redirect_iam(self, method, url, *args, **kwargs):
    url = url.replace("https://iamcredentials.googleapis.com", sys.argv[1])
    return send(self, method, url, *args, **kwargs)


requests.Session.request = redirect_iam

from src.common.utils.gcs_client import GCSClient

client = GCSClient()
upload = client.generate_upload_presigned_url("tmp/entities/a.png", "image/png")
downloads = asyncio.run(
    client.generate_download_signed_urls(["entities/a.png", "entities/b.png"])
)
print(json.dumps([upload, *downloads.values()]))
"""


class FakeGoogle(BaseHTTPRequestHandler):
    signed: ClassVar[list[tuple[str, str | None]]] = []

    def reply(self, body: str, content_type: str = "application/json") -> None:
        self.send_response(200)
        self.send_header("Metadata-Flavor", "Google")
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path.endswith("/token"):
            self.reply(json.dumps({"access_token": "runtime-token", "expires_in": 999}))
        elif "/service-accounts/" in path:
            self.reply(
                json.dumps(
                    {
                        "email": RUNTIME_ACCOUNT,
                        "scopes": ["https://www.googleapis.com/auth/cloud-platform"],
                        "aliases": ["default"],
                    }
                )
            )
        elif path.endswith("/universe-domain"):
            self.reply("googleapis.com", "text/plain")
        else:
            self.reply("project", "text/plain")

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.signed.append((self.path, self.headers["Authorization"]))
        self.reply(json.dumps({"signedBlob": base64.b64encode(SIGNATURE).decode()}))

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def fake_google():
    FakeGoogle.signed = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGoogle)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_urls_are_signed_through_iam_on_cloud_run(tmp_path, fake_google):
    result = subprocess.run(
        [sys.executable, "-c", PROBE, f"http://{fake_google}"],
        check=False,
        cwd=tmp_path,
        env={
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(BACKEND_DIR),
            **BASE_ENV,
            "HOME": str(tmp_path),
            "CLOUDSDK_CONFIG": str(tmp_path),  # no gcloud credentials
            "GCE_METADATA_HOST": fake_google,
            "GCE_METADATA_IP": fake_google,
            "HTTPS_PROXY": "http://127.0.0.1:9",  # nothing may reach Google
        },
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    urls = json.loads(result.stdout.strip().splitlines()[-1])
    assert len(urls) == 3
    for url in urls:
        query = parse_qs(urlsplit(url).query)
        assert query["X-Goog-Credential"][0].startswith(f"{RUNTIME_ACCOUNT}/")
        assert query["X-Goog-Signature"] == [SIGNATURE.hex()]
    path = f"/v1/projects/-/serviceAccounts/{RUNTIME_ACCOUNT}:signBlob"
    assert FakeGoogle.signed == [(path, "Bearer runtime-token")] * 3
