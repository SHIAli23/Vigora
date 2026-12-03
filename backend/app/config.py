from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent

# Hosting providers such as Render give "postgres://..." or "postgresql://...".
# SQLAlchemy needs the driver in the URL, and this project uses psycopg 3.
_POSTGRES_PREFIXES = ("postgres://", "postgresql://")
_PSYCOPG_PREFIX = "postgresql+psycopg://"


class Settings(BaseSettings):
    """Application settings, read from environment variables and backend/.env."""

    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://vigora:vigora@localhost:5432/vigora"
    # Development default, so the project starts without a .env file.
    secret_key: str = "change-me-to-a-long-random-text-at-least-32-chars"
    token_expire_hours: int = 12
    upload_dir: Path = BACKEND_DIR / "uploads"
    max_photo_mb: int = 5
    report_limit_count: int = 5
    report_limit_minutes: int = 10
    # Password changes per user, so the current password cannot be guessed by trying.
    password_limit_count: int = 5
    password_limit_minutes: int = 15
    seed_demo_data: bool = True
    frontend_dir: Path = PROJECT_DIR / "frontend"

    # Web Push for witness questions when the app is closed. Empty keys = push is off.
    # Generate a pair with: python -m scripts.vapid_keys
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    # Contact address the push services can use if something goes wrong.
    vapid_subject: str = "mailto:admin@example.com"

    # Our trained photo classifier (see services/photo_model). Off by default; turning it on
    # needs the packages in requirements-vision.txt. The model runs on this server.
    photo_model_enabled: bool = False
    photo_model_id: str = "sheniz/vigora-photo-classifier"
    # Below this confidence the result is shown as "not sure".
    photo_model_min_confidence: float = 0.6

    # Our real-vs-AI model for where a photo probably comes from (see services/photo_origin).
    # Off by default; needs the packages in requirements-vision.txt. Without it the origin line
    # is worked out from the photo check alone.
    photo_origin_enabled: bool = False
    photo_origin_model: str = "SHIAli23/vigora-photo-origin"

    # A local language model that reads the citizen's text for the situation guide (see
    # services/guide_model). Off by default; needs the packages in requirements-vision.txt and
    # about 6 GB of RAM. It runs on this server only.
    guide_model_enabled: bool = False
    guide_model_id: str = "INSAIT-Institute/BgGPT-Gemma-2-2.6B-IT-v1.0"
    # After this many seconds the model's answer is ignored and the rules' result stays.
    guide_model_timeout_s: float = 60
    guide_model_max_new_tokens: int = 200
    # Short first-aid advice written by the guide model in the chat (checked by safe_advice).
    # Off: the model only reads the messages; questions then go to the operator.
    guide_chat_advice: bool = True

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        """Turn a provider's postgres:// or postgresql:// URL into postgresql+psycopg://."""
        for prefix in _POSTGRES_PREFIXES:
            if url.startswith(prefix):
                return _PSYCOPG_PREFIX + url[len(prefix):]
        return url


settings = Settings()
