from fastapi.testclient import TestClient


def test_correlation_id_generated_when_absent(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    cid = r.headers["x-correlation-id"]
    assert len(cid) == 32


def test_valid_correlation_id_is_echoed(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"X-Correlation-ID": "broker-req-123456"})
    assert r.headers["x-correlation-id"] == "broker-req-123456"


def test_malformed_correlation_id_is_replaced(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"X-Correlation-ID": "bad id\r\nx"})
    assert r.headers["x-correlation-id"] != "bad id\r\nx"
    assert len(r.headers["x-correlation-id"]) == 32


def test_errors_are_problem_details_with_correlation_id(client: TestClient) -> None:
    r = client.get("/api/v1/does-not-exist", headers={"X-Correlation-ID": "trace-abcdef12"})
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["correlation_id"] == "trace-abcdef12"


def test_validation_errors_do_not_echo_input(client: TestClient) -> None:
    r = client.post(
        "/api/v1/auth/dev-token", json={"tenant": "t", "email": "secret-value-not-email"}
    )
    assert r.status_code == 422
    assert r.json()["code"] == "validation_failed"
    assert "secret-value-not-email" not in r.text
