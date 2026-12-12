from unittest import TestCase
from fastapi.testclient import TestClient
from ui.main import app


class Dashboard(TestCase):
    def test_assets(self) -> None:
        with TestClient(app) as client:
            for url in ("/", "/healthz", "/static/app.css", "/static/app.js"):
                self.assertEqual(client.get(url).status_code, 200)
            self.assertIn("frame-ancestors 'none'", client.get("/").headers["Content-Security-Policy"])

    def test_gateway(self) -> None:
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/other").status_code, 404)
            self.assertEqual(client.post("/api/incidents", json={}).status_code, 403)
            self.assertEqual(client.post("/api/incidents", content=b"a"*4100,
                headers={"X-Signalroom":"1"}).status_code, 413)
