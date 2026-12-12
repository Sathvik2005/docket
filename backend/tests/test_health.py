from fastapi.testclient import TestClient
from redis import Redis

from intakeflow.core.db import get_engine, make_engine
from intakeflow.core.redis import get_redis


def test_health_ok(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_ready_ok_with_all_dependencies(client: TestClient) -> None:
    r = client.get("/api/v1/ready")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert {k: v["status"] for k, v in body["checks"].items()} == {
        "database": "ok",
        "storage": "ok",
        "redis": "ok",
    }


def test_database_down_makes_ready_fail_but_health_stays_ok(client: TestClient) -> None:
    dead = make_engine("postgresql+psycopg://nobody@127.0.0.1:1/none", connect_timeout_s=1)
    client.app.dependency_overrides[get_engine] = lambda: dead  # type: ignore[attr-defined]

    ready = client.get("/api/v1/ready")
    assert ready.status_code == 503
    assert ready.json()["checks"]["database"] == {
        "status": "fail",
        "required": True,
        "error": "database_unreachable",
    }
    assert "nobody" not in ready.text  # connection details are not leaked
    assert client.get("/api/v1/health").status_code == 200


def test_redis_down_is_degraded_not_unready(client: TestClient) -> None:
    dead = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    client.app.dependency_overrides[get_redis] = lambda: dead  # type: ignore[attr-defined]

    r = client.get("/api/v1/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "degraded"
    assert r.json()["checks"]["redis"]["status"] == "degraded"


def test_unwritable_storage_makes_ready_fail(client: TestClient, monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from intakeflow.core import config

    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("INTAKEFLOW_STORAGE_DIR", str(blocker / "sub"))
    config.get_settings.cache_clear()
    r = client.get("/api/v1/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["storage"]["status"] == "fail"
