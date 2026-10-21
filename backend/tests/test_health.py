def test_health_meldet_ok(client):
    antwort = client.get("/health")

    assert antwort.status_code == 200
    assert antwort.json() == {"status": "ok"}
