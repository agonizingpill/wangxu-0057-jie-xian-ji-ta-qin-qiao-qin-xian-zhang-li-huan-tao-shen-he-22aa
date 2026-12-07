"""HTTP-level tests for the blind validation endpoints using a fake connection."""
import os
import sys
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATABASE_URL", "postgresql://tester@localhost/testdb")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("PROJECT_ID", "test-project")
os.environ.setdefault("JWT_SECRET", "0123456789abcdef0123456789abcdef")
os.environ.setdefault("SEED_DEMO", "false")

import pytest
from fastapi.testclient import TestClient

from core import access, audit
from domain import blind_routes
from main import app
from tests.test_blind_flow import FakeConn
from tests.test_blind_logic import _seed_like_rows

@pytest.fixture()
def client(monkeypatch):
    conn = FakeConn(_seed_like_rows(48))
    locks = []

    @contextmanager
    def fake_transaction():
        yield conn

    def fake_lock(c, bridge):
        locks.append(blind_routes.LOCK_KEY[bridge])

    monkeypatch.setattr(blind_routes, "transaction", fake_transaction)
    monkeypatch.setattr(blind_routes, "_lock", fake_lock)
    monkeypatch.setattr(audit, "record", lambda *a, **k: None)
    app.dependency_overrides[access.identity] = lambda: {
        "id": 1, "username": "tester", "role": "admin",
    }
    try:
        yield TestClient(app), conn, locks
    finally:
        app.dependency_overrides.clear()


def test_create_blind_score_endpoint(client):
    http, conn, locks = client
    resp = http.post("/blind-scores?bridge=fixed")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["blind_count"] == 12 and body["fit_count"] == 36
    assert body["tension_mae"] is not None and body["action_mae"] is not None
    assert locks == [blind_routes.LOCK_KEY["fixed"]]


def test_list_and_get_score_endpoints(client):
    http, conn, _ = client
    created = http.post("/blind-scores?bridge=fixed").json()
    listing = http.get("/blind-scores").json()
    assert [row["id"] for row in listing] == [created["id"]]
    only_fixed = http.get("/blind-scores?bridge=fixed").json()
    assert len(only_fixed) == 1
    detail = http.get(f"/blind-scores/{created['id']}").json()
    assert detail["id"] == created["id"]
    assert http.get("/blind-scores/9999").status_code == 404


def test_correction_endpoint_withdraws_cross_side_score(client):
    http, conn, _ = client
    score = http.post("/blind-scores?bridge=fixed").json()
    payload = {"original_code": score["fit_codes"][0], "revised_code": score["blind_codes"][0]}
    resp = http.post("/bench-corrections?bridge=fixed", json=payload)
    assert resp.status_code == 201, resp.text
    assert resp.json()["withdrawn_scores"] == [score["id"]]
    detail = http.get(f"/blind-scores/{score['id']}").json()
    assert detail["status"] == "withdrawn"
    assert detail["tension_mae"] is None and detail["action_mae"] is None


def test_correction_rejects_bad_payload(client):
    http, _, _ = client
    resp = http.post("/bench-corrections?bridge=fixed", json={"original_code": "x", "revised_code": "y"})
    assert resp.status_code == 422


def test_inseparable_corpus_returns_409_and_no_score(monkeypatch):
    conn = FakeConn(_seed_like_rows(48))
    # Strip all labels: no eligible records for a blind split.
    for row in conn.histories.values():
        row["instrument_code"] = None
        row["kit_code"] = None

    @contextmanager
    def fake_transaction():
        yield conn

    monkeypatch.setattr(blind_routes, "transaction", fake_transaction)
    monkeypatch.setattr(audit, "record", lambda *a, **k: None)
    app.dependency_overrides[access.identity] = lambda: {
        "id": 1, "username": "tester", "role": "admin",
    }
    try:
        resp = TestClient(app).post("/blind-scores?bridge=fixed")
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 409
    assert conn.scores == {}                          # 分不开 -> 不给成绩
