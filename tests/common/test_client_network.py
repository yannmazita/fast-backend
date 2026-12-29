import pytest
from starlette.requests import Request

from src.common.utils.dependencies import get_client_network


@pytest.mark.parametrize(
    ("address", "network"),
    [
        ("8.8.8.8", "8.8.8.8/32"),
        ("2600:1901:0:1::1", "2600:1901:0:1::/64"),
        ("2600:1901:0:1:ffff::9", "2600:1901:0:1::/64"),
        ("2600:1901:0:2::1", "2600:1901:0:2::/64"),
        ("::ffff:8.8.8.8", "8.8.8.8/32"),
        ("10.0.0.1", None),
        ("127.0.0.1", None),
        ("169.254.1.1", None),
        ("::1", None),
        ("unknown", None),
    ],
)
def test_client_network(address, network):
    request = Request({"type": "http", "client": (address, 0)})
    assert get_client_network(request) == network


def test_client_network_without_a_client():
    assert get_client_network(Request({"type": "http", "client": None})) is None
