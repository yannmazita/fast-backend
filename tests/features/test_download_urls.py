import threading
from types import SimpleNamespace

import pytest

from src.common.utils import gcs_client as module
from tests.features.fake_gcs import FakeBucket, make_gcs_client


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(module, "time", lambda: clock.now)
    return clock


@pytest.fixture
def client(clock):
    """A client that numbers its signatures and records what it signed."""
    client = make_gcs_client(FakeBucket())
    client.signed = []

    def sign(name: str) -> str:
        client.signed.append(name)
        return f"https://signed.example/{name}?n={len(client.signed)}"

    client.generate_download_signed_url = sign
    return client


async def test_urls_are_reused_for_a_third_of_their_lifetime(client, clock):
    first = await client.generate_download_signed_urls(["a", "a", "b"])
    clock.now += 299
    assert await client.generate_download_signed_urls(["b", "a"]) == first
    assert sorted(client.signed) == ["a", "b"]

    clock.now += 2
    renewed = await client.generate_download_signed_urls(["a"])

    assert renewed["a"] != first["a"]
    assert client._download_urls.keys() == {"a"}  # expired entries are dropped


async def test_only_new_images_are_signed(client):
    await client.generate_download_signed_urls(["a"])

    urls = await client.generate_download_signed_urls(["a", "b"])

    assert client.signed == ["a", "b"]
    assert urls.keys() == {"a", "b"}


async def test_failed_signature_is_not_remembered(client):
    sign = client.generate_download_signed_url

    def fail(name):
        raise RuntimeError("IAM unavailable")

    client.generate_download_signed_url = fail
    with pytest.raises(RuntimeError):
        await client.generate_download_signed_urls(["a"])

    client.generate_download_signed_url = sign
    assert (await client.generate_download_signed_urls(["a"])).keys() == {"a"}


async def test_images_are_signed_in_parallel(client):
    together = threading.Barrier(16, timeout=5)  # breaks unless 16 run at once

    def sign(name: str) -> str:
        together.wait()
        return f"https://signed.example/{name}"

    client.generate_download_signed_url = sign
    names = [f"entities/{i}" for i in range(16)]

    assert await client.generate_download_signed_urls(names) == {
        name: f"https://signed.example/{name}" for name in names
    }


def test_requests_share_one_client():
    assert module.get_gcs_client() is module.get_gcs_client()
