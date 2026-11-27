from pathlib import Path

import pytest
from pydantic import ValidationError

from opsbridge.config import Settings


def test_defaults_are_safe() -> None:
    settings = Settings()
    assert settings.allow_private_hosts is False
    assert settings.catalog_path is None
    assert settings.http_host == "127.0.0.1"
    assert 0 < settings.connect_timeout_seconds <= settings.read_timeout_seconds


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    catalog = tmp_path / "catalog.json"
    monkeypatch.setenv("OPSBRIDGE_ALLOW_PRIVATE_HOSTS", "true")
    monkeypatch.setenv("OPSBRIDGE_READ_TIMEOUT_SECONDS", "1.5")
    monkeypatch.setenv("OPSBRIDGE_LOG_LEVEL", "debug")
    monkeypatch.setenv("OPSBRIDGE_CATALOG_PATH", str(catalog))

    settings = Settings()

    assert settings.allow_private_hosts is True
    assert settings.read_timeout_seconds == 1.5
    assert settings.log_level == "DEBUG"
    assert settings.catalog_path == catalog


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OPSBRIDGE_CONNECT_TIMEOUT_SECONDS", "0"),
        ("OPSBRIDGE_READ_TIMEOUT_SECONDS", "600"),
        ("OPSBRIDGE_MAX_RESPONSE_BYTES", "10"),
        ("OPSBRIDGE_HTTP_PORT", "70000"),
        ("OPSBRIDGE_LOG_LEVEL", "chatty"),
    ],
)
def test_rejects_out_of_range_values(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_are_immutable() -> None:
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.allow_private_hosts = True  # type: ignore[misc]


def test_unknown_keyword_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(allow_privat_hosts=True)  # type: ignore[call-arg]
