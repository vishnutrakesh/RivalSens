"""Runtime configuration. All secrets come from environment variables (or a local, git-ignored .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Tiny .env loader (never overrides real environment variables)."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    demo_mode: bool
    database_path: str
    backend_api_token: str
    default_tenant: str
    olostep_api_key: str
    olostep_base_url: str
    crustdata_api_key: str
    crustdata_base_url: str
    crustdata_api_version: str
    crustdata_cache_ttl_hours: int
    regulatory_source_url: str
    allowed_regulatory_hosts: tuple[str, ...]
    http_timeout: float
    http_max_retries: int
    http_retry_base: float
    outbox_max_attempts: int
    outbox_backoff_base: int
    outbox_claim_lease: int

    @property
    def mode(self) -> str:
        return "demo" if self.demo_mode else "live"

    @property
    def effective_token(self) -> str:
        """In demo mode a documented default token is used if none is set; never in live mode."""
        if self.backend_api_token:
            return self.backend_api_token
        return "demo-token" if self.demo_mode else ""


def get_settings() -> Settings:
    """Read settings fresh from the environment (keeps tests simple)."""
    db_path = os.environ.get("DATABASE_PATH") or str(ROOT / "data" / "rivalsens.db")
    if not os.path.isabs(db_path):
        db_path = str((ROOT / db_path).resolve())
    hosts = os.environ.get("ALLOWED_REGULATORY_HOSTS", "fssai.gov.in,egazette.gov.in,egazette.nic.in")
    return Settings(
        demo_mode=_bool("DEMO_MODE", True),
        database_path=db_path,
        backend_api_token=os.environ.get("BACKEND_API_TOKEN", ""),
        default_tenant=os.environ.get("DEFAULT_TENANT_ID", "default"),
        olostep_api_key=os.environ.get("OLOSTEP_API_KEY", ""),
        olostep_base_url=os.environ.get("OLOSTEP_BASE_URL", "https://api.olostep.com/v1").rstrip("/"),
        crustdata_api_key=os.environ.get("CRUSTDATA_API_KEY", ""),
        crustdata_base_url=os.environ.get("CRUSTDATA_BASE_URL", "https://api.crustdata.com").rstrip("/"),
        crustdata_api_version=os.environ.get("CRUSTDATA_API_VERSION", "2025-11-01"),
        crustdata_cache_ttl_hours=_int("CRUSTDATA_CACHE_TTL_HOURS", 168),
        regulatory_source_url=os.environ.get(
            "REGULATORY_SOURCE_URL",
            "https://www.fssai.gov.in/notifications.php?notification=gazette-notification",
        ),
        allowed_regulatory_hosts=tuple(h.strip().lower() for h in hosts.split(",") if h.strip()),
        http_timeout=_float("HTTP_TIMEOUT_SECONDS", 60.0),
        http_max_retries=_int("HTTP_MAX_RETRIES", 3),
        http_retry_base=_float("HTTP_RETRY_BASE_SECONDS", 0.5),
        outbox_max_attempts=_int("OUTBOX_MAX_ATTEMPTS", 5),
        outbox_backoff_base=_int("OUTBOX_BACKOFF_BASE_SECONDS", 30),
        outbox_claim_lease=_int("OUTBOX_CLAIM_LEASE_SECONDS", 300),
    )
