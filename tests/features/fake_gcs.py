"""In-memory stand-in for the parts of google.cloud.storage.Bucket we use."""

from dataclasses import dataclass, field
from itertools import count

from google.api_core.exceptions import NotFound, PreconditionFailed

from src.common.utils.gcs_client import GCSClient
from tests.photos import PNG

_generations = count(1)


@dataclass
class FakeBlob:
    bucket: FakeBucket
    name: str
    content_type: str | None = None
    size: int | None = None
    generation: int | None = None
    data: bytes = PNG

    def download_as_bytes(self) -> bytes:
        current = self.bucket.objects.get(self.name)
        if current is None or current.generation != self.generation:
            raise NotFound(self.name)
        return self.data

    def upload_from_string(
        self, data: bytes, content_type: str, if_generation_match: int
    ) -> None:
        current = self.bucket.objects.get(self.name)
        if if_generation_match != (current.generation if current else 0):
            raise PreconditionFailed(self.name)
        self.bucket.uploads.append(self.name)
        self.bucket.put(self.name, content_type, len(data), data)

    def delete(self, **_kwargs) -> None:
        self.bucket.deleted.append(self.name)
        if self.bucket.fail_deletes:
            raise RuntimeError("delete failed")
        if self.bucket.objects.pop(self.name, None) is None:
            raise NotFound(self.name)

    def generate_signed_url(self, **kwargs) -> str:
        return f"https://signed.example/{self.name}?method={kwargs['method']}"


@dataclass
class FakeBucket:
    objects: dict[str, FakeBlob] = field(default_factory=dict)
    uploads: list[str] = field(default_factory=list)  # names the API wrote
    deleted: list[str] = field(default_factory=list)
    fail_deletes: bool = False

    def put(
        self,
        name: str,
        content_type: str = "image/png",
        size: int = 1024,
        data: bytes = PNG,
    ):
        self.objects[name] = FakeBlob(
            self, name, content_type, size, next(_generations), data
        )
        return self.objects[name]

    def blob(self, name: str) -> FakeBlob:
        return self.objects.get(name) or FakeBlob(self, name)

    def get_blob(self, name: str, **_kwargs) -> FakeBlob | None:
        return self.objects.get(name)

    def list_blobs(self, prefix: str = "") -> list[FakeBlob]:
        return [blob for name, blob in self.objects.items() if name.startswith(prefix)]


def make_gcs_client(bucket: FakeBucket) -> GCSClient:
    client = GCSClient()
    client._client = object()  # skip ADC; the bucket is all the code touches
    client._bucket = bucket  # type: ignore[assignment]
    return client
