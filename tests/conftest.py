import os
import re
import tempfile

_dir = tempfile.mkdtemp(prefix="qv_test_")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_dir}/test.db"
os.environ["ADMIN_EMAIL"] = "admin@test.com"
os.environ["ADMIN_PASSWORD"] = "clave-admin-123"
os.environ["PLANTILLA_INICIAL"] = os.path.join(os.path.dirname(__file__), "fixtures", "plantilla_sanitizada.xlsx")
os.environ["ENTORNO"] = "test"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services import seed  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    seed.inicializar()
    with SessionLocal() as s:
        yield s


class Cliente:
    def __init__(self):
        self.c = TestClient(app, base_url="http://testserver")
        self.c.headers.update({"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36"})
        self.csrf = ""

    def login(self, email="admin@test.com", pw="clave-admin-123"):
        r = self.c.get("/login")
        tok = re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)
        r = self.c.post("/login", data={"email": email, "password": pw, "csrf": tok}, follow_redirects=False)
        assert r.status_code == 303, r.text[:200]
        page = self.c.get("/panel")
        self.csrf = re.search(r'name="csrf" content="([^"]+)"', page.text).group(1)
        return self

    def subir(self, *archivos):
        files = [("archivos", (n, d)) for n, d in archivos]
        r = self.c.post("/api/cargar", files=files, headers={"X-CSRF-Token": self.csrf})
        assert r.status_code == 200, r.text
        return r.json()["resultados"]

    def post(self, url, json=None):
        return self.c.post(url, json=json, headers={"X-CSRF-Token": self.csrf})


@pytest.fixture()
def admin(db):
    return Cliente().login()
