import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import Settings, create_app
from questionair.bank import DatabaseManager
from questionair.services import Services


class AttemptSecurityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = DatabaseManager(str(Path(tmp.name) / "bank.db"))
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.services = Services(self.store, clock=lambda: self.now)
        self.client = TestClient(
            create_app(Settings(admin_token="x" * 32), services=self.services)
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.document = {
            "schema_version": 2,
            "id": "quiz",
            "title": "Quiz",
            "locales": {"fr": {}},
            "fields": [
                {
                    "id": "question",
                    "type": "single",
                    "prompt": "Question",
                    "choices": [
                        {"value": "a", "label": "A"},
                        {"value": "b", "label": "B"},
                    ],
                    "shuffle_choices": True,
                }
            ],
            "assessment": {
                "items": {
                    "question": {"answers": ["a"], "explanation": "private explanation"}
                },
                "time_limit_seconds": 60,
                "feedback": "none",
            },
        }
        revision = self.services.save_form(self.document)["revision"]
        self.services.publish_form("quiz", revision)

    def start(self):
        response = self.client.post("/api/v1/forms/quiz/attempts", json={"seed": 7})
        self.assertEqual(response.status_code, 201, response.text)
        attempt = response.json()
        return (
            attempt,
            "/api/v1/attempts/" + attempt["id"],
            {"Authorization": "Bearer " + attempt["token"]},
        )

    def test_checkpoint_cannot_change_randomization_or_locale(self):
        attempt, path, headers = self.start()
        with closing(self.store._connect()) as conn:
            checkpoint = json.loads(
                conn.execute(
                    "SELECT checkpoint_json FROM attempts WHERE id=?", (attempt["id"],)
                ).fetchone()[0]
            )
        for key, value in (("seed", 9), ("locale", "fr")):
            with self.subTest(key=key):
                changed = dict(checkpoint, **{key: value})
                response = self.client.put(
                    path + "/checkpoint",
                    headers=headers,
                    json={"version": 0, "checkpoint": changed},
                )
                self.assertEqual(response.status_code, 409, response.text)
                state = self.client.get(path, headers=headers).json()["state"]
                self.assertEqual(state["version"], 0)
                self.assertEqual(state["answers"], {})

    def test_wrong_capability_cannot_mutate_and_feedback_none_stays_private(self):
        first, path, headers = self.start()
        second, _, _ = self.start()
        other = {"Authorization": "Bearer " + second["token"]}
        payload = {"version": 0, "field_id": "question", "value": "a"}
        self.assertEqual(
            self.client.put(path + "/answers", headers=other, json=payload).status_code,
            404,
        )
        self.assertEqual(self.client.delete(path, headers=other).status_code, 404)
        self.assertEqual(
            self.client.put(
                path + "/answers", headers=headers, json=payload
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.put(
                path + "/answers", headers=headers, json=payload
            ).status_code,
            409,
        )
        response = self.client.post(
            path + "/submission", headers=headers, json={"version": 1}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("items", response.json()["result"])
        self.assertNotIn("private explanation", response.text)
        self.assertNotIn("assessment", str(first["definition"]))

    def test_expired_preversion_cannot_be_retried_after_reconciliation(self):
        _, path, headers = self.start()
        self.now += timedelta(seconds=60)
        state = self.client.get(path, headers=headers).json()["state"]
        self.assertEqual(state["status"], "expired")
        self.assertEqual(state["version"], 1)
        response = self.client.post(
            path + "/submission", headers=headers, json={"version": 0}
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.client.get(path, headers=headers).json()["state"], state)

    def test_submission_at_deadline_returns_expired_result(self):
        _, path, headers = self.start()
        self.now += timedelta(seconds=60)
        response = self.client.post(
            path + "/submission", headers=headers, json={"version": 0}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "expired")
        self.assertEqual(response.json()["version"], 1)


if __name__ == "__main__":
    unittest.main()
