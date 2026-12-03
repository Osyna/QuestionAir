import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import Settings, create_app
from backend.previews import PreviewStore
from questionair.bank import DatabaseManager
from questionair.diagnostics import diagnostics
from questionair.forms import Form
from questionair.services import Services


DOCUMENT = {
    "schema_version": 2,
    "id": "preview",
    "title": "Preview",
    "fields": [
        {"id": "first", "type": "text", "prompt": "First", "required": False},
        {"id": "second", "type": "text", "prompt": "Second"},
    ],
}


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DatabaseManager(str(Path(self.tmp.name) / "test.db"))
        self.addCleanup(self.store.close)
        self.client = TestClient(
            create_app(Settings(admin_token="x" * 32), services=Services(self.store))
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.auth = {"Authorization": "Bearer " + "x" * 32}

    def test_preview_lifecycle_and_no_attempts(self):
        self.assertEqual(
            self.client.post(
                "/api/v1/previews", json={"definition": DOCUMENT}
            ).status_code,
            401,
        )
        created = self.client.post(
            "/api/v1/previews", headers=self.auth, json={"definition": DOCUMENT}
        )
        self.assertEqual(created.status_code, 201)
        preview = created.json()
        path = "/api/v1/previews/" + preview["id"]
        self.assertNotIn("assessment", preview["definition"])
        skip = self.client.post(
            path + "/answers",
            headers=self.auth,
            json={"version": 0, "field_id": "first", "operation": "skip"},
        )
        self.assertEqual(skip.status_code, 200)
        answer = self.client.post(
            path + "/answers",
            headers=self.auth,
            json={"version": 1, "field_id": "second", "value": "yes"},
        )
        self.assertEqual(answer.status_code, 200)
        previous = self.client.post(
            path + "/navigation",
            headers=self.auth,
            json={"version": 2, "direction": "previous"},
        )
        self.assertEqual(previous.status_code, 200)
        revise = self.client.post(
            path + "/answers",
            headers=self.auth,
            json={
                "version": 3,
                "field_id": "first",
                "operation": "revise",
                "value": "changed",
            },
        )
        self.assertEqual(revise.status_code, 200)
        self.assertEqual(
            revise.json()["answers"], {"first": "changed", "second": "yes"}
        )
        self.assertEqual(
            self.client.post(
                path + "/submission", headers=self.auth, json={"version": 3}
            ).status_code,
            409,
        )
        final = self.client.post(
            path + "/submission", headers=self.auth, json={"version": 4}
        )
        self.assertEqual(final.status_code, 200)
        self.assertEqual(final.json()["status"], "submitted")
        self.assertEqual(
            self.client.get(path, headers=self.auth).json()["state"]["status"],
            "submitted",
        )
        with closing(self.store._connect()) as conn:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 0
            )
        self.assertEqual(self.client.delete(path, headers=self.auth).status_code, 204)
        self.assertEqual(self.client.get(path, headers=self.auth).status_code, 404)

    def test_submission_validation_and_retry(self):
        created = self.client.post(
            "/api/v1/previews", headers=self.auth, json={"definition": DOCUMENT}
        ).json()
        path = "/api/v1/previews/" + created["id"]
        response = self.client.post(
            path + "/submission", headers=self.auth, json={"version": 0}
        )
        self.assertEqual(response.status_code, 422)
        self.client.post(
            path + "/answers",
            headers=self.auth,
            json={"version": 0, "field_id": "first", "operation": "skip"},
        )
        self.client.post(
            path + "/answers",
            headers=self.auth,
            json={"version": 1, "field_id": "second", "value": "ok"},
        )
        first = self.client.post(
            path + "/submission", headers=self.auth, json={"version": 2}
        )
        retry = self.client.post(
            path + "/submission", headers=self.auth, json={"version": 2}
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(retry.json(), first.json())

    def test_assessment_is_private_until_submission(self):
        document = {
            "schema_version": 2,
            "id": "exam",
            "title": "Exam",
            "fields": [
                {
                    "id": "q",
                    "type": "single",
                    "prompt": "Question",
                    "choices": [
                        {"value": "a", "label": "A"},
                        {"value": "b", "label": "B"},
                    ],
                }
            ],
            "assessment": {
                "items": {
                    "q": {
                        "answers": ["a"],
                        "points": 2,
                        "explanation": "Secret explanation",
                    }
                }
            },
        }
        created = self.client.post(
            "/api/v1/previews", headers=self.auth, json={"definition": document}
        )
        self.assertEqual(created.status_code, 201)
        self.assertNotIn("Secret explanation", created.text)
        path = "/api/v1/previews/" + created.json()["id"]
        response = self.client.post(
            path + "/answers",
            headers=self.auth,
            json={"version": 0, "field_id": "q", "value": "a"},
        )
        self.assertNotIn("Secret explanation", response.text)
        result = self.client.post(
            path + "/submission", headers=self.auth, json={"version": 1}
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["result"]["earned"], 2)
        self.assertEqual(
            result.json()["result"]["items"][0]["explanation"], "Secret explanation"
        )

    def test_idle_expiry_and_lru(self):
        now = [0.0]
        store = PreviewStore(capacity=2, ttl=1800, clock=lambda: now[0])
        store.put("a", object())
        store.put("b", object())
        store.get("a")
        store.put("c", object())
        self.assertIsNone(store.get("b"))
        now[0] = 1800
        self.assertIsNone(store.get("a"))
        self.assertIsNone(store.get("c"))

    def test_diagnostics_warns_on_unreachable_and_missing_translations(self):
        document = {
            "schema_version": 2,
            "id": "d",
            "title": "D",
            "locales": {"fr": {}},
            "fields": [
                {
                    "id": "a",
                    "type": "single",
                    "prompt": "A",
                    "choices": [{"value": "x", "label": "X"}],
                    "routes": {"x": "c"},
                },
                {"id": "b", "type": "text", "prompt": "B"},
                {"id": "c", "type": "text", "prompt": "C"},
            ],
        }
        warnings = diagnostics(Form(document))
        self.assertTrue(
            any(
                item["code"] == "unreachable_field" and item["path"] == "fields[1]"
                for item in warnings
            )
        )
        self.assertTrue(any(item["code"] == "missing_translation" for item in warnings))
