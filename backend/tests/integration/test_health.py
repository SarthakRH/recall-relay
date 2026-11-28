def test_liveness_is_public_and_minimal(client):
    response = client.get("/api/v1/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "no-cache" in response["Cache-Control"]


def test_liveness_rejects_mutation(client):
    assert client.post("/api/v1/health/live").status_code == 405
