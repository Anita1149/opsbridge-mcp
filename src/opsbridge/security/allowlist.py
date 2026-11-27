"""Outbound URL policy (SSRF gate).

``UrlPolicy.check_url`` is a pure, offline check run at catalog load and again before every
request. ``UrlPolicy.resolve_and_check`` adds a best-effort DNS check right before connecting;
the hard guarantee is still the closed catalog plus no agent-supplied URLs.
"""

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str, int], Awaitable[list[str]]]

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_PORTS = {"http": 80, "https": 443}

METADATA_HOSTNAMES = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
METADATA_ADDRESSES = frozenset(
    ipaddress.ip_address(a)
    for a in ("169.254.169.254", "169.254.170.2", "100.100.100.200", "fd00:ec2::254")
)

_UNSAFE_CHARS = re.compile(r"[\x00-\x20\x7f\\]")
# Hosts like "2130706433", "0x7f.1" or "0177.0.0.1" that resolvers treat as IPv4 literals
# even though ipaddress.ip_address() rejects them.
_NUMERIC_HOST = re.compile(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]*|[0-9]*))*")


class UrlPolicyError(ValueError):
    """A URL the outbound policy refuses. ``reason`` is the stable code callers log."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Target:
    scheme: str
    host: str
    port: int
    ip: IPAddress | None


def parse_target(url: str) -> Target:
    """Structural checks only: scheme, userinfo, host, port, ambiguous IP literals."""
    if not isinstance(url, str) or not url:
        raise UrlPolicyError("malformed_url", "URL must be a non-empty string")
    if _UNSAFE_CHARS.search(url):
        raise UrlPolicyError("malformed_url", "whitespace, control characters or backslashes")

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UrlPolicyError("scheme_not_allowed", "only http and https are allowed")
    if "@" in parts.netloc:
        raise UrlPolicyError("userinfo_not_allowed", "credentials in URLs are not allowed")

    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise UrlPolicyError("missing_host", "URL has no host")
    try:
        port = parts.port or DEFAULT_PORTS[scheme]
    except ValueError as exc:
        raise UrlPolicyError("invalid_port", "port is not a valid number") from exc

    ip = _parse_ip(host)
    if ip is None and _NUMERIC_HOST.fullmatch(host):
        raise UrlPolicyError("ambiguous_ip_literal", "non-canonical numeric host")
    return Target(scheme=scheme, host=host, port=port, ip=ip)


@dataclass(frozen=True, slots=True)
class UrlPolicy:
    allowed_hosts: frozenset[str]
    allow_private: bool = False

    def check_url(self, url: str) -> Target:
        target = parse_target(url)
        if target.host in METADATA_HOSTNAMES:
            raise UrlPolicyError("metadata_host", "cloud metadata endpoints are blocked")
        if target.ip is not None:
            self.check_address(target.ip)
        elif _is_localhost_name(target.host) and not self.allow_private:
            raise UrlPolicyError("private_address", "loopback hosts are blocked")
        if target.host not in self.allowed_hosts:
            raise UrlPolicyError("host_not_allowed", "host is not in the service catalog")
        return target

    def check_address(self, ip: IPAddress) -> None:
        effective = _unmap(ip)
        # Before the private-address check: 169.254.169.254 is link-local, and allow_private
        # must not open cloud metadata.
        if effective in METADATA_ADDRESSES:
            raise UrlPolicyError("metadata_host", "cloud metadata endpoints are blocked")
        if effective.is_multicast or effective.is_unspecified:
            raise UrlPolicyError("non_unicast_address", "multicast/unspecified address")
        if not effective.is_global and not self.allow_private:
            raise UrlPolicyError("private_address", "loopback/private/link-local address")

    async def resolve_and_check(
        self, target: Target, resolver: Resolver | None = None
    ) -> tuple[IPAddress, ...]:
        """Best-effort DNS rebinding check: one private answer fails the whole host.

        httpx resolves again when it connects, so a record can still change in between.
        The closed catalog, not this lookup, is the guarantee.
        """
        if target.ip is not None:
            self.check_address(target.ip)
            return (target.ip,)
        resolve = resolver or system_resolver
        try:
            raw = await resolve(target.host, target.port)
        except OSError as exc:
            raise UrlPolicyError("dns_failure", "host did not resolve") from exc
        if not raw:
            raise UrlPolicyError("dns_failure", "host did not resolve")
        addresses = tuple(ipaddress.ip_address(a) for a in raw)
        for address in addresses:
            self.check_address(address)
        return addresses


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def _parse_ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _unmap(ip: IPAddress) -> IPAddress:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_localhost_name(host: str) -> bool:
    return host == "localhost" or host.endswith(".localhost")
