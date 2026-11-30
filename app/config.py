"""Application configuration loaded from environment / .env.

Secrets (the GitHub token) live only here and in the .env file. They are never
sent to templates, API responses, logs or exports.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from pydantic import BaseModel, SecretStr, field_validator

BASE_DIR = Path(__file__).resolve().parent.parent
# Tests point DEVSOURCE_ENV_FILE elsewhere so they never read your real .env or data folder
ENV_FILE = Path(os.getenv("DEVSOURCE_ENV_FILE") or BASE_DIR / ".env")
APP_NAME = "DevSource"
APP_VERSION = "0.1.0"

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.-]+$")


def in_codespace() -> bool:
    return os.getenv("CODESPACES") == "true"


def codespace_host(port: int) -> str | None:
    """The address GitHub Codespaces forwards `port` to (e.g. name-8765.app.github.dev), else None.

    The server still binds to 127.0.0.1 inside the codespace; Codespaces' port forwarding (private to
    your GitHub account by default) is what reaches it from your browser.
    """
    name, domain = os.getenv("CODESPACE_NAME", ""), os.getenv("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "")
    if not in_codespace() or not _HOSTNAME_RE.fullmatch(name) or not _HOSTNAME_RE.fullmatch(domain):
        return None
    return f"{name}-{port}.{domain}"


def public_url(port: int) -> str:
    """How a browser reaches `port`: the forwarded Codespaces address, or 127.0.0.1 on your own PC."""
    host = codespace_host(port)
    return f"https://{host}" if host else f"http://127.0.0.1:{port}"


def allowed_hosts(port: int) -> list[str]:
    hosts = ["127.0.0.1", "localhost", "[::1]", "testserver"]
    forwarded = codespace_host(port)
    return [*hosts, forwarded] if forwarded else hosts


class Settings(BaseModel):
    github_token: SecretStr | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    viewer_port: int = 8766  # the read-only database site
    log_level: str = "INFO"
    data_dir: Path = BASE_DIR / "data"
    # When the fetched-profiles store passes this many rows it is saved to Excel and cleared
    profile_archive_limit: int = 10_000

    # Hard limits (not user-editable at runtime)
    resume_max_bytes: int = 10 * 1024 * 1024
    graphql_batch_size: int = 10  # 20 made GitHub time out (502) on most batches with the full profile query
    search_page_size: int = 100

    @property
    def viewer_url(self) -> str:
        return public_url(self.viewer_port)

    @property
    def app_url(self) -> str:
        return public_url(self.port)

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, v: str) -> str:
        if v not in LOOPBACK_HOSTS:
            raise ValueError(f"DEVSOURCE_HOST must be a loopback address, got {v!r}")
        return v

    @property
    def database_path(self) -> Path:
        return self.data_dir / "devsource.db"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path.as_posix()}"

    @property
    def resume_dir(self) -> Path:
        return self.data_dir / "resumes"

    @property
    def default_export_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def has_token(self) -> bool:
        return bool(self.github_token and self.github_token.get_secret_value().strip())

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.resume_dir, self.default_export_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)


def _build_settings() -> Settings:
    load_dotenv(ENV_FILE, override=True)
    token = os.getenv("GITHUB_TOKEN", "").strip() or None
    if in_codespace() and not (dotenv_values(ENV_FILE).get("GITHUB_TOKEN") or "").strip():
        # Codespaces puts its own GITHUB_TOKEN in the environment (for git). DevSource only uses a token
        # you add yourself (Settings writes it to .env), so the optional-token choice stays yours.
        token = None
    data_dir = os.getenv("DEVSOURCE_DATA_DIR", "").strip()
    return Settings(
        github_token=SecretStr(token) if token else None,
        host=os.getenv("DEVSOURCE_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=int(os.getenv("DEVSOURCE_PORT", "8765")),
        viewer_port=int(os.getenv("DEVSOURCE_VIEWER_PORT", "8766")),
        log_level=os.getenv("DEVSOURCE_LOG_LEVEL", "INFO").upper(),
        data_dir=Path(data_dir) if data_dir else BASE_DIR / "data",
        profile_archive_limit=int(os.getenv("DEVSOURCE_PROFILE_LIMIT", "10000")),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return _build_settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()


def write_env_value(key: str, value: str) -> None:
    """Set KEY=value in .env, preserving every other line."""
    lines: list[str] = []
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    elif (BASE_DIR / ".env.example").exists():
        lines = (BASE_DIR / ".env.example").read_text(encoding="utf-8").splitlines()
    if "\n" in value or "\r" in value:
        raise ValueError("Value must be a single line")
    out, found = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.environ[key] = value
