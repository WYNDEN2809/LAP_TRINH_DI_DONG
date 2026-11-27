import os
import unittest

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app


class TestM4WebServing(unittest.TestCase):
    def setUp(self) -> None:
        self._old_web_device_id = os.environ.get("WEB_DEVICE_ID")
        self.client = TestClient(app)

    def tearDown(self) -> None:
        if self._old_web_device_id is None:
            os.environ.pop("WEB_DEVICE_ID", None)
        else:
            os.environ["WEB_DEVICE_ID"] = self._old_web_device_id
        get_settings.cache_clear()

    def test_root_and_static_index_inject_web_device_id(self) -> None:
        os.environ["WEB_DEVICE_ID"] = "a41f0000-0000-4000-8000-0000000009c2"
        get_settings.cache_clear()

        for path in ("/", "/static/index.html"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200)
            self.assertIn(
                'data-device-id="a41f0000-0000-4000-8000-0000000009c2"',
                resp.text,
            )
            self.assertIn('id="count-input"', resp.text)
            self.assertIn('id="history-count"', resp.text)
            self.assertIn('id="clear-all-btn"', resp.text)
            self.assertIn('value="RANDOM" selected', resp.text)
            self.assertIn('id="detail-delete-btn"', resp.text)
            self.assertIn('id="detail-retry-btn"', resp.text)
            self.assertIn('id="dlq-tbody"', resp.text)
            self.assertIn('id="dlq-replay-all-btn"', resp.text)
            self.assertNotIn('id="composer-tabs"', resp.text)
            self.assertNotIn('id="campaign-form"', resp.text)
            self.assertNotIn('id="campaigns-tbody"', resp.text)
            self.assertNotIn('value="notifi_all"', resp.text)
            self.assertNotIn("{{WEB_DEVICE_ID}}", resp.text)
            self.assertNotIn("{{CAMPAIGNS_ENABLED}}", resp.text)

        self.assertEqual(self.client.get("/campaigns").status_code, 404)

    def test_web_device_id_is_html_escaped(self) -> None:
        os.environ["WEB_DEVICE_ID"] = 'bad"onmouseover="alert(1)'
        get_settings.cache_clear()

        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('bad"onmouseover="alert(1)', resp.text)
        self.assertIn("bad&quot;onmouseover=&quot;alert(1)", resp.text)

    def test_static_assets_served(self) -> None:
        css_resp = self.client.get("/static/style.css")
        self.assertEqual(css_resp.status_code, 200)
        self.assertIn("--accent-blue", css_resp.text)

        js_resp = self.client.get("/static/app.js")
        self.assertEqual(js_resp.status_code, 200)
        self.assertIn("visibilitychange", js_resp.text)
