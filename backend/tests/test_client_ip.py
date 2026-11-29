"""The client IP behind trusted proxies (SEC6C-M2, ``app.core.ratelimit.client_ip``):
``X-Forwarded-For`` is believed only from a peer in ``GD_TRUSTED_PROXIES``."""

from collections.abc import Iterator

import pytest
from starlette.requests import Request

from app.core.config import get_settings, parse_networks
from app.core.ratelimit import client_ip


def _request(peer: str, forwarded: list[str] | None = None) -> Request:
    headers = [(b"x-forwarded-for", v.encode()) for v in forwarded or []]
    return Request(
        {"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 1)}
    )


@pytest.fixture(autouse=True)
def _default_trust(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "trusted_proxies", "127.0.0.1,::1,172.16.0.0/12")
    yield


def test_untrusted_peer_header_is_ignored() -> None:
    assert client_ip(_request("203.0.113.7", ["198.51.100.1"])) == "203.0.113.7"


def test_trusted_peer_gives_the_forwarded_client() -> None:
    assert client_ip(_request("127.0.0.1", ["198.51.100.1"])) == "198.51.100.1"
    assert client_ip(_request("172.18.0.5", ["198.51.100.2"])) == "198.51.100.2"
    assert client_ip(_request("::1", ["2001:db8::9"])) == "2001:db8::9"


def test_the_rightmost_untrusted_hop_wins_so_a_client_cannot_spoof_the_chain() -> None:
    # The client claimed 1.1.1.1; the trusted proxy appended the address it really saw.
    request = _request("127.0.0.1", ["1.1.1.1, 198.51.100.3, 172.18.0.2"])
    assert client_ip(request) == "198.51.100.3"
    # Several headers are one list.
    assert client_ip(_request("127.0.0.1", ["1.1.1.1", "198.51.100.4"])) == "198.51.100.4"


def test_missing_or_malformed_header_falls_back_to_the_peer() -> None:
    assert client_ip(_request("127.0.0.1")) == "127.0.0.1"
    assert client_ip(_request("127.0.0.1", ["not-an-ip"])) == "127.0.0.1"


def test_only_trusted_hops_gives_the_leftmost() -> None:
    assert client_ip(_request("127.0.0.1", ["172.18.0.9, 127.0.0.1"])) == "172.18.0.9"


def test_trust_list_is_configurable() -> None:
    settings = get_settings()
    settings.trusted_proxies = "10.0.0.0/8"
    assert client_ip(_request("127.0.0.1", ["198.51.100.1"])) == "127.0.0.1"
    assert client_ip(_request("10.1.2.3", ["198.51.100.1"])) == "198.51.100.1"


def test_bad_trust_list_is_refused() -> None:
    with pytest.raises(ValueError):
        parse_networks("127.0.0.1,not-a-network")
