from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Service settings. Every value comes from a PYSCRAP_* variable or from .env."""

    model_config = SettingsConfigDict(env_prefix="PYSCRAP_", env_file=".env", extra="ignore")

    # The keys that callers send as `api_key`. Give each caller its own key.
    api_keys: list[str] = Field(default_factory=list)

    host: str = "127.0.0.1"
    port: int = 8790

    # The Chromium binary for render_js. The system binary avoids a second download.
    chromium_path: str = "/usr/bin/chromium"
    browser_concurrency: int = 3
    # Camoufox pages open at one time. Camoufox opens only for a Cloudflare challenge.
    stealth_concurrency: int = 2
    http_concurrency: int = 16

    # The minimum time between two requests to the same target host.
    per_host_interval: float = 0.5

    # The default timeout for one target request, in seconds. Some slow
    # origins need more than 2 minutes to send one page.
    timeout: float = 140.0

    # Set to true only in tests. It lets the service fetch private addresses.
    allow_private: bool = False


@lru_cache
def settings() -> Settings:
    return Settings()
