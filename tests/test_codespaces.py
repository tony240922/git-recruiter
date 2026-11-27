"""Running inside GitHub Codespaces: forwarded addresses are accepted; nothing changes on a normal PC."""

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from app import config  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import create_app, run_migrations  # noqa: E402
from app.viewer import create_viewer  # noqa: E402

NAME, DOMAIN = "fuzzy-train-5x7q", "app.github.dev"
APP = f"https://{NAME}-8765.{DOMAIN}"
H = {"X-DevSource": "1"}


@pytest.fixture
def codespace(monkeypatch):
    monkeypatch.setenv("CODESPACES", "true")
    monkeypatch.setenv("CODESPACE_NAME", NAME)
    monkeypatch.setenv("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", DOMAIN)
    get_settings().ensure_dirs()
    run_migrations()


def test_addresses_outside_a_codespace(monkeypatch):
    monkeypatch.delenv("CODESPACES", raising=False)
    assert config.codespace_host(8765) is None
    assert config.public_url(8766) == "http://127.0.0.1:8766"
    assert config.allowed_hosts(8765) == ["127.0.0.1", "localhost", "[::1]", "testserver"]


def test_forwarded_addresses_inside_a_codespace(codespace, monkeypatch):
    assert config.public_url(8765) == APP
    assert f"{NAME}-8766.{DOMAIN}" in config.allowed_hosts(8766)
    monkeypatch.setenv("CODESPACE_NAME", "bad name/../x")  # never used to build an address
    assert config.codespace_host(8765) is None


def test_app_accepts_its_forwarded_address_and_still_blocks_other_sites(codespace):
    c = TestClient(create_app(), base_url=APP)
    assert c.get("/api/health").json()["app"] == "DevSource"
    assert c.put("/api/preferences", json={}, headers={**H, "Origin": APP}).status_code == 200
    assert c.put("/api/preferences", json={}, headers={**H, "Origin": "https://evil.example"}).status_code == 403
    assert TestClient(create_app(), base_url="https://evil.example").get("/api/health").status_code == 400


def test_database_site_links_back_to_the_forwarded_app(codespace):
    c = TestClient(create_viewer(), base_url=f"https://{NAME}-8766.{DOMAIN}")
    page = c.get("/")
    assert page.status_code == 200 and APP in page.text


def test_codespaces_own_token_is_not_used(codespace, monkeypatch, tmp_path):
    env = tmp_path / ".env"
    monkeypatch.setattr(config, "ENV_FILE", env)
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_injectedbycodespacesxxxxxxxxxxxxxx")
    assert config._build_settings().github_token is None  # only a token you add in Settings (.env) counts

    env.write_text("GITHUB_TOKEN=ghp_addedinsettingsxxxxxxxxxxxxxxxxxxxx\n", encoding="utf-8")
    assert config._build_settings().github_token.get_secret_value().startswith("ghp_added")
