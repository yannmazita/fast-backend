"""A complete environment for the application settings, without a .env file."""

from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

BASE_ENV = {
    "ENVIRONMENT": "development",
    "FRONTEND_BASE_URL": "http://localhost:5173",
    "UPLOADS_GCS_BUCKET_NAME": "bucket",
    "GCS_BASE_URL": "https://storage.googleapis.com",
    "API_BASE_URL": "http://localhost:8080",
    "ORIGINS": '["http://localhost:5173"]',
    "POSTGRES_USER": "postgres",
    "POSTGRES_PASSWORD": "postgres",
    "POSTGRES_DB": "postgres",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "ADMIN_USERNAME": "admin",
    "ADMIN_EMAIL": "admin@example.com",
    "ADMIN_PASSWORD": "secret",
    "SECRET_KEY": "secret-key-that-is-long-enough-for-hs256",
    "ALGORITHM": "HS256",
    "REFRESH_TOKEN_COOKIE_NAME": "refresh",
    "OAUTH_STATE_COOKIE_NAME": "oauth_state",
}
