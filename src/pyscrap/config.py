from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Service settings. Each value comes from an env variable or from .env. The env wins."""

    model_config = SettingsConfigDict(env_prefix="PYSCRAP_", env_file=".env", extra="ignore")

    # The keys that callers send as `api_key`. Give each caller its own key.
    api_keys: list[str] = Field(default_factory=list)

    host: str = "127.0.0.1"
    # Port 0 lets the OS pick a free port.
    port: int = Field(8080, ge=0, le=65535)

    # The Chromium binary for render_js. Empty means the Playwright Chromium.
    chromium_path: str = ""
    browser_concurrency: int = Field(3, ge=1)
    # Camoufox pages open at one time. Camoufox opens only for a Cloudflare challenge.
    stealth_concurrency: int = Field(2, ge=1)
    http_concurrency: int = Field(16, ge=1)

    # The minimum time between two requests to the same target host.
    per_host_interval: float = Field(0.5, ge=0)

    # The default timeout for one target request, in seconds. Some slow
    # origins need more than 2 minutes to send one page.
    timeout: float = Field(140.0, gt=0)

    # Set to true only in tests. It lets the service fetch private addresses.
    allow_private: bool = False

    # The directory for the database and the secrets.
    data_dir: Path = Path("./data")
    log_retention_days: int = Field(14, ge=1)
    # The URL that the proxy test calls. It must answer with the public IP.
    proxy_check_url: str = "https://api.ipify.org?format=json"
    # The reverse proxies that uvicorn trusts for X-Forwarded-*. Empty trusts no proxy.
    # The name has no PYSCRAP_ prefix, because uvicorn uses the same name.
    forwarded_allow_ips: str = Field("", validation_alias="FORWARDED_ALLOW_IPS")
    # The host names that the admin app accepts for a write, comma-separated.
    # The admin app always accepts an IP address and localhost.
    allowed_hosts: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "pyscrap.db"


@lru_cache
def settings() -> Settings:
    return Settings()


def of_app(app: FastAPI) -> Settings:
    """The settings of the app. With none, the settings of the environment."""
    return app.state.settings or settings()
