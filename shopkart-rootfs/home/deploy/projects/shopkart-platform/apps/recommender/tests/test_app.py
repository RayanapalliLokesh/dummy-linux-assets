from app import app


def test_health():
    assert app.test_client().get("/health").json == {"status": "UP"}


def test_recommendations():
    r = app.test_client().get("/recommendations/user00001")
    assert r.status_code == 200 and len(r.json["items"]) == 3
