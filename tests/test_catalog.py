import json
from pathlib import Path

import pytest

from opsbridge.catalog import CatalogError, ServiceCatalog, UnknownServiceError
from opsbridge.security.identifiers import InvalidIdentifierError


def _doc(*services: dict[str, str]) -> str:
    return json.dumps({"services": list(services)})


def _svc(**overrides: str) -> dict[str, str]:
    return {
        "id": "payments",
        "base_url": "https://payments.ops.example",
        "health_path": "/healthz",
        "summary": "Payments API.",
    } | overrides


def test_bundled_sample_catalog_loads() -> None:
    catalog = ServiceCatalog.load()
    assert catalog.ids == ("inventory", "notifications", "payments")
    assert catalog.get("payments").health_url == "https://payments.ops.example/healthz"
    assert catalog.policy.allowed_hosts == frozenset(
        {"payments.ops.example", "inventory.ops.example", "notifications.ops.example"}
    )


def test_loads_operator_file(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(_doc(_svc(id="billing", base_url="https://billing.ops.example/")))
    catalog = ServiceCatalog.load(path)
    assert catalog.get("billing").base_url == "https://billing.ops.example"


def test_missing_file_is_catalog_error(tmp_path: Path) -> None:
    with pytest.raises(CatalogError, match="cannot read catalog"):
        ServiceCatalog.load(tmp_path / "nope.json")


def test_lookup_validates_before_dict_access() -> None:
    catalog = ServiceCatalog.load()
    with pytest.raises(InvalidIdentifierError):
        catalog.get("../payments")
    with pytest.raises(UnknownServiceError):
        catalog.get("billing")


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ("not json", "invalid catalog"),
        (json.dumps({"services": []}), "invalid catalog"),
        (_doc(_svc(), _svc()), "duplicate service ids: payments"),
        (_doc(_svc(id="Payments")), "service_id must match"),
        (_doc(_svc(id="../etc")), "service_id must match"),
        (_doc(_svc(owner="team-a")), "Extra inputs are not permitted"),
        (_doc(_svc(base_url="https://payments.ops.example/v1")), "base_url must be"),
        (_doc(_svc(base_url="https://payments.ops.example?x=1")), "base_url must be"),
        (_doc(_svc(health_path="healthz")), "health_path must be"),
        (_doc(_svc(health_path="/../admin")), "health_path must be"),
        (_doc(_svc(health_path="//evil.example/x")), "health_path must be"),
        (_doc(_svc(health_path="/healthz?debug=1")), "health_path must be"),
    ],
)
def test_rejects_malformed_documents(raw: str, match: str) -> None:
    with pytest.raises(CatalogError, match=match):
        ServiceCatalog.from_json(raw)


@pytest.mark.parametrize(
    ("base_url", "reason"),
    [
        ("https://user:pw@payments.ops.example", "userinfo_not_allowed"),
        ("http://169.254.169.254", "metadata_host"),
        ("http://metadata.google.internal", "metadata_host"),
        ("http://127.0.0.1:8081", "private_address"),
        ("http://10.0.0.8", "private_address"),
        ("ftp://payments.ops.example", "scheme_not_allowed"),
    ],
)
def test_startup_fails_on_policy_violation(base_url: str, reason: str) -> None:
    with pytest.raises(CatalogError, match=reason):
        ServiceCatalog.from_json(_doc(_svc(base_url=base_url)))


def test_private_hosts_allowed_only_with_flag() -> None:
    raw = _doc(_svc(base_url="http://127.0.0.1:8081"))
    catalog = ServiceCatalog.from_json(raw, allow_private_hosts=True)
    assert catalog.get("payments").health_url == "http://127.0.0.1:8081/healthz"


def test_metadata_blocked_even_with_private_flag() -> None:
    with pytest.raises(CatalogError, match="metadata_host"):
        ServiceCatalog.from_json(
            _doc(_svc(base_url="http://169.254.169.254")), allow_private_hosts=True
        )


def test_oversize_catalog_rejected() -> None:
    with pytest.raises(CatalogError, match="exceeds"):
        ServiceCatalog.from_json(" " * (256 * 1024 + 1))
