"""Settings, read from FIG_* environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


def _checkout_web_dir() -> Path:
    """web/dist beside src/, which is where a build lands in a checkout."""
    return Path(__file__).resolve().parents[2] / "web" / "dist"


def _default_hosts() -> list[str]:
    return ["localhost", "127.0.0.1"]


_SHORTEST_SECRET = 32


@dataclass(frozen=True, slots=True, kw_only=True)
class Settings:
    music_dir: Path = Path("/music")
    data_dir: Path = Path("/data")
    allowed_hosts: list[str] = field(default_factory=_default_hosts)
    scan_interval_minutes: int = 30
    transcode_cache_mb: int = 1024
    providers_enabled: bool = True
    wiki_language: str = "en"
    access_team_domain: str | None = None
    access_audience: str | None = None
    # Shared with the MCP service. Without it, fig does not have the route that service uses.
    mcp_secret: str | None = field(default=None, repr=False)
    web_dir: Path | None = field(default_factory=_checkout_web_dir)
    # Not an environment variable. Tests turn it off, and jobs then wait in the queue.
    run_worker: bool = True

    def __post_init__(self) -> None:
        if self.mcp_secret is not None and len(self.mcp_secret) < _SHORTEST_SECRET:
            raise ValueError(f"FIG_MCP_SECRET must be at least {_SHORTEST_SECRET} characters")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        """Read the settings. An empty variable is the same as an unset one."""
        source = os.environ if env is None else env
        values = {k: v.strip() for k, v in source.items() if k.startswith("FIG_") and v.strip()}
        defaults = cls()

        def number(name: str, default: int, least: int) -> int:
            if name not in values:
                return default
            try:
                result = int(values[name])
            except ValueError:
                raise ValueError(f"{name} must be a whole number") from None
            if result < least:
                raise ValueError(f"{name} must be at least {least}")
            return result

        def flag(name: str, default: bool) -> bool:
            if name not in values:
                return default
            word = values[name].lower()
            if word in ("1", "true", "yes", "on"):
                return True
            if word in ("0", "false", "no", "off"):
                return False
            raise ValueError(f"{name} must be true or false")

        def path(name: str, default: Path) -> Path:
            return Path(values[name]) if name in values else default

        hosts = [h.strip() for h in values.get("FIG_ALLOWED_HOSTS", "").split(",") if h.strip()]
        return cls(
            music_dir=path("FIG_MUSIC_DIR", defaults.music_dir),
            data_dir=path("FIG_DATA_DIR", defaults.data_dir),
            allowed_hosts=hosts or defaults.allowed_hosts,
            scan_interval_minutes=number(
                "FIG_SCAN_INTERVAL_MINUTES", defaults.scan_interval_minutes, 1
            ),
            transcode_cache_mb=number("FIG_TRANSCODE_CACHE_MB", defaults.transcode_cache_mb, 0),
            providers_enabled=flag("FIG_PROVIDERS_ENABLED", defaults.providers_enabled),
            wiki_language=values.get("FIG_WIKI_LANGUAGE", defaults.wiki_language),
            access_team_domain=values.get("FIG_ACCESS_TEAM_DOMAIN"),
            access_audience=values.get("FIG_ACCESS_AUDIENCE"),
            mcp_secret=values.get("FIG_MCP_SECRET"),
            web_dir=Path(values["FIG_WEB_DIR"]) if "FIG_WEB_DIR" in values else defaults.web_dir,
        )
