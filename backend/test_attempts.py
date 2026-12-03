import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import Settings, create_app
from questionair.bank import DatabaseManager
from questionair.model import Question
from questionair.services import Services


class AttemptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DatabaseManager(str(Path(self.tmp.name) / "bank.db"))
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.services = Services(self.store, clock=lambda: self.now)
        self.token = "a" * 32
        self.client = TestClient(
            create_app(Settings(admin_token=self.token), services=self.services)
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        document = {
            "schema_version": 2,
            "id": "quiz",
            "title": "Quiz",
            "fields": [
                {
                    "id": "one",
                    "type": "single",
                    "prompt": "One?",
                    "choices": [
                        {"value": "a", "label": "A"},
                        {"value": "b", "label": "B"},
                    ],
                },
                {
                    "id": "two",
                    "type": "single",
                    "prompt": "Two?",
                    "choices": [
                        {"value": "a", "label": "A"},
                        {"value": "b", "label": "B"},
                    ],
                },
            ],
            "assessment": {
                "items": {
                    "one": {"answers": ["a"], "explanation": "secret"},
                    "two": {"answers": ["b"]},
                },
                "time_limit_seconds": 60,
            },
        }
        self.revision = self.services.save_form(document)["revision"]
        self.services.publish_form("quiz", self.revision)

    def start(self):
        response = self.client.post("/api/v1/forms/quiz/attempts", json={"seed": 7})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_isolation_scoring_idempotency_and_deletion(self):
        first, second = self.start(), self.start()
        self.assertNotIn("assessment", first["definition"])
        self.assertNotIn("secret", str(first))
        path = "/api/v1/attempts/" + first["id"]
        headers = {"Authorization": "Bearer " + first["token"]}
        self.assertEqual(
            self.client.get(
                path, headers={"Authorization": "Bearer " + second["token"]}
            ).status_code,
            404,
        )
        missing = self.client.get(path)
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(missing.headers["www-authenticate"], "Bearer")
        malformed = self.client.get(path, headers={"Authorization": "Basic wrong"})
        self.assertEqual(malformed.status_code, 401)
        self.assertEqual(malformed.headers["www-authenticate"], "Bearer")
        answer = self.client.put(
            path + "/answers",
            headers=headers,
            json={"version": 0, "field_id": "one", "value": "a"},
        )
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json()["version"], 1)
        stale = self.client.put(
            path + "/answers",
            headers=headers,
            json={"version": 0, "field_id": "two", "value": "b"},
        )
        self.assertEqual(stale.status_code, 409)
        submit = self.client.post(
            path + "/submission", headers=headers, json={"version": 1}
        )
        self.assertEqual(submit.status_code, 200, submit.text)
        self.assertEqual(submit.json()["result"]["earned"], 1)
        self.assertEqual(submit.json()["result"]["possible"], 2)
        retry = self.client.post(
            path + "/submission", headers=headers, json={"version": 1}
        )
        self.assertEqual(retry.json(), submit.json())
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 204)
        self.assertEqual(self.client.get(path, headers=headers).status_code, 404)

    def test_expiry_scores_saved_answers_once(self):
        attempt = self.start()
        path = "/api/v1/attempts/" + attempt["id"]
        headers = {"Authorization": "Bearer " + attempt["token"]}
        self.assertEqual(
            self.client.put(
                path + "/answers",
                headers=headers,
                json={"version": 0, "field_id": "one", "value": "a"},
            ).status_code,
            200,
        )
        self.now += timedelta(seconds=60)
        expired = self.client.get(path, headers=headers).json()["state"]
        self.assertEqual(expired["status"], "expired")
        self.assertEqual(expired["version"], 2)
        self.assertEqual(expired["result"]["earned"], 1)
        self.assertEqual(
            self.client.get(path, headers=headers).json()["state"], expired
        )
        self.assertEqual(
            self.client.post(
                path + "/submission", headers=headers, json={"version": 1}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                path + "/submission", headers=headers, json={"version": 2}
            ).json(),
            expired,
        )
        self.assertEqual(
            self.client.put(
                path + "/answers",
                headers=headers,
                json={"version": 2, "field_id": "two", "value": "b"},
            ).status_code,
            409,
        )
        with closing(self.store._connect()) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM attempt_events WHERE attempt_id=? AND kind=?",
                    (attempt["id"], "expired"),
                ).fetchone()[0],
                1,
            )

    def test_concurrent_answer_compare_and_swap(self):
        attempt = self.start()

        def submit(value):
            try:
                self.services.mutate_attempt(
                    attempt["id"],
                    attempt["token"],
                    0,
                    "submit",
                    field_id="one",
                    value=value,
                )
                return "ok"
            except ValueError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(submit, ["a", "b"]))
        self.assertCountEqual(outcomes, ["ok", "state_conflict"])

    def test_rate_limit_and_health(self):
        self.assertEqual(self.client.get("/health/live").status_code, 200)
        self.assertEqual(self.client.get("/health/ready").status_code, 200)
        for _ in range(30):
            self.assertEqual(
                self.client.post("/api/v1/forms/quiz/attempts", json={}).status_code,
                201,
            )
        limited = self.client.post("/api/v1/forms/quiz/attempts", json={})
        self.assertEqual(limited.status_code, 429)
        self.assertIn("retry-after", limited.headers)

    def test_generated_quiz_is_immutable_and_preserves_choice_keys(self):
        question = Question(
            subject="math",
            keywords=["sum"],
            question_id="a",
            question_text="Two?",
            question_type="single",
            choices={"A!": "Yes", "B": "No"},
            answers=["A!"],
            source_file="private",
            created_at="2026-01-01",
        )
        self.store.insert_question(question)
        response = self.client.post(
            "/api/v1/quiz-attempts", json={"count": 1, "subject": "math", "seed": 3}
        )
        self.assertEqual(response.status_code, 201, response.text)
        attempt = response.json()
        self.assertNotIn("private", str(attempt))
        field = attempt["state"]["current"]
        self.assertEqual(field["choices"][0]["value"], "A!")
        path = "/api/v1/attempts/" + attempt["id"]
        auth = {"Authorization": "Bearer " + attempt["token"]}
        with closing(self.store._connect()) as conn, conn:
            conn.execute("DELETE FROM questions")
        self.assertEqual(
            self.client.put(
                path + "/answers",
                headers=auth,
                json={"version": 0, "field_id": field["id"], "value": "A!"},
            ).status_code,
            200,
        )
        result = self.client.post(
            path + "/submission", headers=auth, json={"version": 1}
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["result"]["earned"], 1)

    def test_unscored_submission_requires_answers_and_logs_are_private(self):
        form = self.services.save_form(
            {
                "schema_version": 2,
                "id": "survey",
                "title": "Survey",
                "fields": [{"id": "text", "type": "text", "prompt": "secret prompt"}],
            }
        )
        self.services.publish_form("survey", form["revision"])
        attempt = self.client.post("/api/v1/forms/survey/attempts", json={}).json()
        path = "/api/v1/attempts/" + attempt["id"]
        auth = {"Authorization": "Bearer " + attempt["token"]}
        with self.assertLogs("questionair.http", level="INFO") as logs:
            self.assertEqual(
                self.client.post(
                    path + "/submission", headers=auth, json={"version": 0}
                ).status_code,
                422,
            )
            self.assertEqual(
                self.client.put(
                    path + "/answers",
                    headers=auth,
                    json={"version": 0, "field_id": "text", "value": "private answer"},
                ).status_code,
                200,
            )
        self.assertNotIn(attempt["token"], str(logs.output))
        self.assertNotIn("private answer", str(logs.output))
        self.assertNotIn("secret prompt", str(logs.output))

    def test_submission_at_deadline_returns_expired_result(self):
        attempt = self.start()
        path = "/api/v1/attempts/" + attempt["id"] + "/submission"
        headers = {"Authorization": "Bearer " + attempt["token"]}
        self.now += timedelta(seconds=60)
        response = self.client.post(path, headers=headers, json={"version": 0})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "expired")
        self.assertEqual(
            self.client.post(path, headers=headers, json={"version": 0}).status_code,
            409,
        )
