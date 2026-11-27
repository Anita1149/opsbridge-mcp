import ipaddress

import pytest

from opsbridge.security.allowlist import Target, UrlPolicy, UrlPolicyError, parse_target

ALLOWED = frozenset({"payments.ops.example", "inventory.ops.example"})


@pytest.fixture
def policy() -> UrlPolicy:
    return UrlPolicy(allowed_hosts=ALLOWED)


def _reason(policy: UrlPolicy, url: str) -> str:
    with pytest.raises(UrlPolicyError) as excinfo:
        policy.check_url(url)
    return excinfo.value.reason


@pytest.mark.parametrize(
    ("url", "port"),
    [
        ("https://payments.ops.example/healthz", 443),
        ("http://payments.ops.example/healthz", 80),
        ("https://PAYMENTS.ops.example./healthz", 443),
        ("https://inventory.ops.example:8443/health", 8443),
    ],
)
def test_allows_catalog_hosts(policy: UrlPolicy, url: str, port: int) -> None:
    target = policy.check_url(url)
    assert target.host in ALLOWED
    assert target.port == port


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://payments.ops.example/", "scheme_not_allowed"),
        ("file:///etc/passwd", "scheme_not_allowed"),
        ("gopher://payments.ops.example/", "scheme_not_allowed"),
        ("//payments.ops.example/", "scheme_not_allowed"),
        ("https://user:pw@payments.ops.example/", "userinfo_not_allowed"),
        ("https://payments.ops.example@evil.example/", "userinfo_not_allowed"),
        ("https://@payments.ops.example/", "userinfo_not_allowed"),
        ("https:///healthz", "missing_host"),
        ("https://payments.ops.example:99999/", "invalid_port"),
        ("https://payments.ops.example:abc/", "invalid_port"),
        ("https://payments.ops.example\\@evil.example/", "malformed_url"),
        ("https://payments.ops.example/ health", "malformed_url"),
        ("https://payments.ops.example/\r\nHost: evil", "malformed_url"),
        ("https://evil.example/", "host_not_allowed"),
        ("https://payments.ops.example.evil.example/", "host_not_allowed"),
    ],
)
def test_rejects_structurally_unsafe_urls(policy: UrlPolicy, url: str, reason: str) -> None:
    assert _reason(policy, url) == reason


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/",
        "http://[fd00:ec2::254]/",
        "http://100.100.100.200/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://metadata.google.internal./",
        "http://instance-data/",
    ],
)
def test_blocks_metadata_even_when_private_allowed(url: str) -> None:
    permissive = UrlPolicy(allowed_hosts=frozenset(), allow_private=True)
    assert _reason(permissive, url) == "metadata_host"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://localhost/",
        "http://api.localhost/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://192.168.1.10/",
        "http://169.254.10.10/",
        "http://100.64.0.1/",
        "http://[fe80::1]/",
        "http://[fc00::1]/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
def test_blocks_private_addresses_by_default(policy: UrlPolicy, url: str) -> None:
    assert _reason(policy, url) == "private_address"


NON_UNICAST_HOSTS = frozenset({"0.0.0.0", "::", "224.0.0.1"})  # noqa: S104


@pytest.mark.parametrize("url", ["http://0.0.0.0/", "http://[::]/", "http://224.0.0.1/"])
def test_blocks_non_unicast_always(url: str) -> None:
    permissive = UrlPolicy(allowed_hosts=NON_UNICAST_HOSTS, allow_private=True)
    assert _reason(permissive, url) == "non_unicast_address"


@pytest.mark.parametrize(
    "url",
    ["http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/"],
)
def test_rejects_ambiguous_numeric_hosts(policy: UrlPolicy, url: str) -> None:
    assert _reason(policy, url) == "ambiguous_ip_literal"


def test_private_flag_allows_loopback_demo() -> None:
    demo = UrlPolicy(allowed_hosts=frozenset({"127.0.0.1", "localhost"}), allow_private=True)
    assert demo.check_url("http://127.0.0.1:8081/healthz").port == 8081
    assert demo.check_url("http://localhost:8081/healthz").host == "localhost"


def test_private_flag_does_not_widen_the_host_set() -> None:
    demo = UrlPolicy(allowed_hosts=frozenset({"127.0.0.1"}), allow_private=True)
    assert _reason(demo, "http://10.0.0.5/") == "host_not_allowed"


def test_parse_target_is_structural_only() -> None:
    target = parse_target("https://anything.example:444/x")
    assert target == Target(scheme="https", host="anything.example", port=444, ip=None)


def _resolver(*addresses: str):
    async def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    return resolve


async def test_resolve_accepts_public_addresses(policy: UrlPolicy) -> None:
    target = policy.check_url("https://payments.ops.example/healthz")
    resolved = await policy.resolve_and_check(target, _resolver("93.184.215.14"))
    assert resolved == (ipaddress.ip_address("93.184.215.14"),)


@pytest.mark.parametrize(
    ("addresses", "reason"),
    [
        (("10.1.2.3",), "private_address"),
        (("93.184.215.14", "127.0.0.1"), "private_address"),
        (("169.254.169.254",), "metadata_host"),
        ((), "dns_failure"),
    ],
)
async def test_resolve_rejects_rebinding_to_internal(
    policy: UrlPolicy, addresses: tuple[str, ...], reason: str
) -> None:
    target = policy.check_url("https://payments.ops.example/healthz")
    with pytest.raises(UrlPolicyError) as excinfo:
        await policy.resolve_and_check(target, _resolver(*addresses))
    assert excinfo.value.reason == reason


async def test_resolve_maps_os_errors(policy: UrlPolicy) -> None:
    async def failing(host: str, port: int) -> list[str]:
        raise OSError("nodename nor servname provided")

    target = policy.check_url("https://payments.ops.example/healthz")
    with pytest.raises(UrlPolicyError) as excinfo:
        await policy.resolve_and_check(target, failing)
    assert excinfo.value.reason == "dns_failure"


async def test_resolve_skips_dns_for_ip_literals() -> None:
    demo = UrlPolicy(allowed_hosts=frozenset({"127.0.0.1"}), allow_private=True)

    async def must_not_call(host: str, port: int) -> list[str]:
        raise AssertionError("resolver called for an IP literal")

    target = demo.check_url("http://127.0.0.1:8081/healthz")
    assert await demo.resolve_and_check(target, must_not_call) == (
        ipaddress.ip_address("127.0.0.1"),
    )
