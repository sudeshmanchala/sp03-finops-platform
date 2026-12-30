"""Application configuration loaded from environment variables."""

import math
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


def required_metric_days(window_days: int) -> int:
    """Return required unique telemetry days (90% coverage, minimum 1 day)."""
    return max(1, math.ceil(window_days * 0.9))


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"

    # Data source: "fixture" or "aws"
    data_source: str = "fixture"
    aws_region: str = "us-east-1"
    aws_readonly_access_key_id: str = ""
    aws_readonly_secret_access_key: str = ""
    aws_mutation_access_key_id: str = ""
    aws_mutation_secret_access_key: str = ""

    # Storage: "sqlite" or "postgres"
    storage_backend: str = "sqlite"
    database_url: str = "postgresql://finops:finops@localhost:5432/finops_db"
    sqlite_path: str = str(BASE_DIR / "finops_state.db")

    # API auth keys
    api_key_manager: str = "dev-manager-key"
    api_key_approver: str = "dev-approver-key"

    # Optional Resend API settings (preferred for SaaS; empty falls back to SMTP or dry-run)
    resend_api_key: str = ""
    resend_from: str = "onboarding@resend.dev"

    # Optional SMTP notification settings (if empty, notify-manager runs in safe dry-run mode)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    manager_email: str = ""

    # Paths
    fixtures_dir: Path = BASE_DIR / "fixtures"
    policies_dir: Path = BASE_DIR / "policies"

    # Thresholds & safety bounds
    cpu_idle_threshold_pct: float = 10.0
    mem_idle_threshold_pct: float = 20.0
    min_metric_samples: int = 27
    proposal_ttl_minutes: int = 30
    change_window_start_utc_hour: int = 0
    change_window_end_utc_hour: int = 24
    reconciliation_tolerance_pct: float = 1.0


settings = Settings()
