import os

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@localhost:5432/sitescout_test")
os.environ["OFFLINE_DEMO"] = "true"
os.environ["SEED_DEMO"] = "false"
os.environ["LLM_BASE_URL"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.services import jobs  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app import models  # noqa: F401
    from app.main import app

    Base.metadata.drop_all(engine)
    jobs.SYNC["enabled"] = True  # run background jobs inline so tests are deterministic
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(engine)


def H(uid):
    return {"X-User-Id": str(uid)}
