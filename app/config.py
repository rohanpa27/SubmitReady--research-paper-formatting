"""Settings, all from environment variables so nothing secret lives in the repo."""
import os
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


DATA_DIR = Path(env("DATA_DIR", "data"))
# when set, the site is hidden from anyone who has not opened the secret link (/?key=...)
PREVIEW_KEY = env("PREVIEW_KEY")
BASE_URL = env("BASE_URL", "http://localhost:8000").rstrip("/")
SITE_NAME = env("SITE_NAME", "SubmitReady")
SUPPORT_EMAIL = env("SUPPORT_EMAIL")
PRODUCTION = env("PRODUCTION") == "1"
CLIENT_IP_HEADER = env("CLIENT_IP_HEADER").lower()

ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
EXTRACT_MODEL = env("EXTRACT_MODEL", "claude-opus-5-6")

MIN_FREE_BYTES = int(env("MIN_FREE_MB", "300")) * 1024 * 1024  # stop taking uploads below this
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET")
STRIPE_PRICE_ID = env("STRIPE_PRICE_ID")
STRIPE_PRICE_ID_ANNUAL = env("STRIPE_PRICE_ID_ANNUAL")  # optional yearly price

SMTP_HOST = env("SMTP_HOST")
SMTP_PORT = int(env("SMTP_PORT", "587"))
SMTP_USER = env("SMTP_USER")
SMTP_PASSWORD = env("SMTP_PASSWORD")
SMTP_FROM = env("SMTP_FROM")

FREE_LIMIT = int(env("FREE_LIMIT", "3"))
PRO_LIMIT = int(env("PRO_LIMIT", "100"))
RESTYLE_LIMIT = int(env("RESTYLE_LIMIT", "10"))  # the only per-use AI cost a subscriber can run up
PRO_PRICE_LABEL = env("PRO_PRICE_LABEL", "$10")
PRO_ANNUAL_LABEL = env("PRO_ANNUAL_LABEL", "$84")
PERIOD_DAYS = 30
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
FILE_TTL_SECONDS = 60 * 60


def billing_enabled() -> bool:
    return bool(STRIPE_SECRET_KEY and STRIPE_PRICE_ID and STRIPE_WEBHOOK_SECRET)


def ai_enabled() -> bool:
    return bool(ANTHROPIC_API_KEY)
