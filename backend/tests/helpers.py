from fastapi.testclient import TestClient


def login(client: TestClient, email: str, tenant: str = "acme-insurance") -> dict[str, str]:
    r = client.post("/api/v1/auth/dev-token", json={"tenant": tenant, "email": email})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


ADMIN = "admin@acme.example"
INTAKE = "intake@acme.example"
REVIEWER = "reviewer@acme.example"
SENIOR = "senior.reviewer@acme.example"
INTEGRATIONS = "integrations@acme.example"
GLOBEX = "reviewer@globex.example"
