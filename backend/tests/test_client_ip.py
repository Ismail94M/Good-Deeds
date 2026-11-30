"""The client IP behind trusted proxies (SEC6C-M2, ``app.core.ratelimit.client_ip``):
``X-Forwarded-For`` is believed only from a peer in ``GD_TRUSTED_PROXIES``."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.core.config import Settings, get_settings, parse_networks
from app.core.ratelimit import client_ip
from app.main import app
from tests.identity.helpers import publish_limits

REPO = Path(__file__).parents[2]
DEFAULT_TRUST: str = Settings.model_fields["trusted_proxies"].default
WEB, GATEWAY = "172.30.57.10", "172.30.57.1"  # docker-compose.yml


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
    with pytest.raises(ValueError):
        parse_networks("*")  # uvicorn's "trust everyone"


def _compose_trust() -> str:
    text = (REPO / "docker-compose.yml").read_text("utf-8")
    match = re.search(r"^ +GD_TRUSTED_PROXIES: (\S+)$", text, re.MULTILINE)
    assert match is not None
    return match[1]


def test_default_trust_is_loopback_only() -> None:
    assert DEFAULT_TRUST == "127.0.0.1,::1"
    get_settings().trusted_proxies = DEFAULT_TRUST
    for peer in ("172.17.0.1", "172.18.0.1", GATEWAY, WEB, "10.0.0.1", "192.168.1.20"):
        assert client_ip(_request(peer, ["198.51.100.1"])) == peer


def test_uvicorn_and_the_app_share_the_same_default() -> None:
    for name in ("docker-compose.yml", "backend/Dockerfile"):
        text = (REPO / name).read_text("utf-8")
        assert re.findall(r"GD_TRUSTED_PROXIES:-([^}]+)}", text) == [DEFAULT_TRUST], name


def test_compose_trusts_single_addresses_and_only_the_web_proxy() -> None:
    trust = _compose_trust()
    assert all(network.num_addresses == 1 for network in parse_networks(trust))
    assert f"ipv4_address: {WEB}" in (REPO / "docker-compose.yml").read_text("utf-8")
    get_settings().trusted_proxies = trust
    assert client_ip(_request(WEB, ["198.51.100.1"])) == "198.51.100.1"
    for peer in (GATEWAY, "172.30.57.130", "172.18.0.1"):
        assert client_ip(_request(peer, ["198.51.100.1"])) == peer
    # Only the entry the proxy appended counts.
    assert client_ip(_request(WEB, [f"127.0.0.1, {GATEWAY}"])) == GATEWAY


async def _login_status(trust: str, peer: str, email: str, forwarded: str) -> int:
    """A failed login as deployed: through uvicorn's proxy-header middleware."""
    served = ProxyHeadersMiddleware(app, trusted_hosts=trust)  # type: ignore[arg-type]
    transport = ASGITransport(app=served, client=(peer, 40000))  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="http://test") as visitor:
        response = await visitor.post(
            "/api/auth/login",
            json={"email": email, "password": "wrong-password-1"},
            headers={"X-Forwarded-For": forwarded},
        )
    return response.status_code


def test_a_peer_that_is_not_an_address_counts_as_unknown() -> None:
    for peer in ("not-an-ip", "", "203.0.113.5:80:80", "x" * 300):
        assert client_ip(_request(peer)) == "unknown"
    # One address, however it is written.
    assert client_ip(_request("2001:DB8:0::9")) == client_ip(_request("2001:db8::9"))


async def test_malformed_entries_from_the_proxy_share_one_login_limit(
    client: AsyncClient, session: AsyncSession
) -> None:
    trust = _compose_trust()
    get_settings().trusted_proxies = trust
    await publish_limits(session, rate_login_ip="2/900")
    await session.commit()
    statuses = [
        await _login_status(trust, WEB, f"nobody{i}@example.com", f"203.0.113.{i}, not-an-ip-{i}")
        for i in range(4)
    ]
    assert statuses == [401, 401, 429, 429]


@pytest.mark.parametrize(
    ("compose", "peer"),
    [(False, "172.18.0.1"), (False, "203.0.113.7"), (True, GATEWAY), (True, "172.30.57.130")],
)
async def test_untrusted_peers_have_one_login_limit(
    client: AsyncClient, session: AsyncSession, compose: bool, peer: str
) -> None:
    trust = _compose_trust() if compose else DEFAULT_TRUST
    get_settings().trusted_proxies = trust
    await publish_limits(session, rate_login_ip="2/900")
    await session.commit()
    statuses = [
        await _login_status(trust, peer, f"nobody{i}@example.com", f"198.51.100.{i + 1}")
        for i in range(4)
    ]
    assert statuses == [401, 401, 429, 429]


async def test_visitors_behind_the_web_proxy_keep_separate_login_limits(
    client: AsyncClient, session: AsyncSession
) -> None:
    trust = _compose_trust()
    get_settings().trusted_proxies = trust
    await publish_limits(session, rate_login_ip="1/900")
    await session.commit()
    email = "nobody@example.com"
    assert await _login_status(trust, WEB, email, "198.51.100.1") == 401
    assert await _login_status(trust, WEB, email, "198.51.100.2") == 401
    assert await _login_status(trust, WEB, email, "198.51.100.1") == 429
    # Only the entry the proxy appended counts.
    assert await _login_status(trust, WEB, email, "203.0.113.99, 198.51.100.1") == 429
