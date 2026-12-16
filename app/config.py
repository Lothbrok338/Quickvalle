"""Configuración por variables de entorno (Railway las inyecta)."""
import os
import secrets


def _db_url() -> str:
    url = os.environ.get("DATABASE_URL", "sqlite:///./data/quickvalle.db")
    # Railway entrega postgres://… ; SQLAlchemy+psycopg3 necesita postgresql+psycopg://
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Settings:
    database_url = _db_url()
    secret_key = os.environ.get("SECRET_KEY") or secrets.token_urlsafe(32)
    secret_is_ephemeral = "SECRET_KEY" not in os.environ
    admin_email = os.environ.get("ADMIN_EMAIL", "admin@quickvalle.local")
    admin_password = os.environ.get("ADMIN_PASSWORD", "")
    entorno = os.environ.get("ENTORNO", "dev")
    cookie_seguro = os.environ.get("COOKIE_SEGURO", "0") == "1"
    max_upload_mb = int(os.environ.get("MAX_UPLOAD_MB", "25"))


settings = Settings()
