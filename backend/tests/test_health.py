from fastapi.testclient import TestClient

from app.main import app


def test_health_meldet_ok():
    # "with" sorgt dafür, dass beim Test auch lifespan läuft, also der Pool öffnet.
    with TestClient(app) as client:
        antwort = client.get("/health")

    assert antwort.status_code == 200
    assert antwort.json() == {"status": "ok"}
