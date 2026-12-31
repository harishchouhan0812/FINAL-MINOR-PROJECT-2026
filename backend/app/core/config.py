from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent


class Settings(BaseSettings):
    app_name: str = "STUDENT OS"
    app_env: str = "development"
    log_level: str = "INFO"
    secret_key: str = "dev-only-change-me"
    encryption_key: str = ""
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    seed_demo_staff: bool = True
    allow_sqlite_in_prod: bool = False
    database_url: str = "sqlite:///./student_os.db"
    redis_url: str = ""
    storage_backend: str = "local"  # local | s3
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_region: str = "auto"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    sentry_dsn: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    cors_origin_regex: str = ""
    trusted_proxies: str = ""
    llm_provider: str = "openai_compatible"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    allow_local_llm_urls: bool = True
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 60
    ranking_cache_ttl_seconds: int = 60
    run_migrations_on_startup: bool = False

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"prod", "production"}

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key.strip())

    def validate_runtime(self) -> None:
        if not self.is_production:
            return
        if not self.secret_key or self.secret_key == "dev-only-change-me" or len(self.secret_key) < 32:
            raise RuntimeError("SECRET_KEY must be a strong random value (32+ chars) in production.")
        if not self.encryption_key or len(self.encryption_key) < 32:
            raise RuntimeError(
                "ENCRYPTION_KEY must be set to a dedicated 32+ char secret in production "
                "(separate from SECRET_KEY so JWT key rotation never breaks encrypted API keys)."
            )
        if self.database_url.startswith("sqlite") and not self.allow_sqlite_in_prod:
            raise RuntimeError(
                "SQLite is blocked in production because container filesystems are ephemeral. "
                "Configure a PostgreSQL DATABASE_URL (or set ALLOW_SQLITE_IN_PROD=true explicitly)."
            )


def get_uploads_dir() -> Path:
    uploads_dir = REPO_ROOT / "uploads"
    (uploads_dir / "profile_pictures").mkdir(parents=True, exist_ok=True)
    return uploads_dir


def get_reports_dir() -> Path:
    reports_dir = BACKEND_ROOT / "generated_reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    return reports_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()
