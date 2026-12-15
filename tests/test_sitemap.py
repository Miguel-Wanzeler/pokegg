from fastapi.testclient import TestClient
from backend.main import app
c = TestClient(app)
def test_sitemap_publico():
    r = c.get("/sitemap.xml"); assert r.status_code == 200
    assert "application/xml" in r.headers["content-type"]
    assert "/pokemon.html?nome=" in r.text and "/counter.html" in r.text
    for p in ["/login.html", "/recuperar.html", "/api/"]:
        assert p not in r.text
def test_robots():
    r = c.get("/robots.txt"); assert r.status_code == 200
    assert "Sitemap:" in r.text and "Disallow: /api/" in r.text
