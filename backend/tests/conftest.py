import os
import secrets
import sys
from pathlib import Path

import fakeredis
import psycopg
import pytest
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

PG_HOST = "127.0.0.1"
PG_PORT = int(os.environ.get("TEST_PG_PORT", "15432"))
PG_USER = "lab"
TEST_DB = "lab_withdrawal_test"

os.environ.setdefault("DATABASE_URL", f"postgresql://{PG_USER}@{PG_HOST}:{PG_PORT}/{TEST_DB}")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", secrets.token_hex(32))
os.environ["SEED_DEMO"] = "false"
os.environ["DEMO_PASSWORD"] = "Local-busker-2026!"

import src.cache as cache  # noqa: E402
from src.database import migrate, pool  # noqa: E402


def _admin_connect():
    return psycopg.connect(
        f"postgresql://{PG_USER}@{PG_HOST}:{PG_PORT}/postgres", autocommit=True,
    )


@pytest.fixture(scope="session")
def database():
    with _admin_connect() as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    pool.open(wait=True)
    migrate()
    yield
    pool.close()
    with _admin_connect() as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(TEST_DB)))


@pytest.fixture()
def redis_client():
    fresh = fakeredis.FakeRedis()
    original = cache.client
    cache.client = fresh
    yield fresh
    cache.client = original


@pytest.fixture()
def clean(database, redis_client):
    from fastapi.testclient import TestClient

    from scripts.seed_demo import seed
    from src.app import app

    with pool.connection() as conn:
        conn.execute(
            "TRUNCATE handoff_events, reviews, withdrawals, runs, datasets, audit_events, users RESTART IDENTITY CASCADE"
        )
    seed()

    # No context manager: pool lifecycle is owned by the session fixture.
    client = TestClient(app)
    yield client


def login(client, username):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": "Local-busker-2026!"},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


@pytest.fixture()
def auth(clean):
    class Tokens:
        analyst = login(clean, "analyst")
        reviewer = login(clean, "reviewer")
        reader = login(clean, "reader")

    return clean, Tokens()


def demo_dataset_id(client, token):
    response = client.get(
        "/api/public-performance-session-categories",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    return response.json()[0]["id"]


def drain_queue():
    from src.services import compute
    processed = 0
    while compute.process_one():
        processed += 1
    return processed


def wait_run(client, token, run_id):
    response = client.get(f"/api/runs/{run_id}", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    return response.json()


def submit_run(client, token, dataset_id, key, parameters=None):
    payload = {"dataset_id": dataset_id}
    if parameters is not None:
        payload["parameters"] = parameters
    response = client.post(
        "/api/runs", json=payload,
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key},
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]
