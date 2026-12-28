import os
import tempfile

import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp()
for name in ("ANTHROPIC_API_KEY", "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PRICE_ID", "PRODUCTION", "SMTP_HOST"):
    os.environ.pop(name, None)

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db, security  # noqa: E402
from app.main import app  # noqa: E402
from scripts.make_sample import build  # noqa: E402


@pytest.fixture
def sample():
    return build()


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    security.limiter.hits.clear()
    db.init()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        test_client.get("/")
        yield test_client
