import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import main
from questionair.bank import DatabaseManager
from questionair.model import Question


class QuizAPITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = DatabaseManager(str(Path(self.tmp.name) / "questions.db"))
        self.addCleanup(self.db.close)
        self.db.insert_question(
            Question(
                subject="math",
                keywords=["arithmetic"],
                question_id="source-1",
                question_text="Two plus two?",
                question_type="multiple_choice",
                choices={"A": "4", "B": "5", "C": "6"},
                answers=["A", "C"],
                source_file="test",
                created_at="2026-01-01",
            )
        )
        settings = main.Settings(admin_token="x" * 32, enable_legacy_api=True)
        self.client = TestClient(
            main.create_app(settings, services=main.Services(self.db))
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_public_facets_are_paginated(self):
        response = self.client.get("/api/v1/subjects")
        self.assertEqual(response.json(), {"items": ["math"], "next_cursor": None})
        self.assertEqual(
            self.client.get("/api/v1/tags").json(),
            {"items": ["arithmetic"], "next_cursor": None},
        )
        self.assertEqual(self.client.get("/api/v1/tags?cursor=!").status_code, 422)

    def test_delivery_and_server_side_grade(self):
        response = self.client.get("/quiz/questions", params={"subject": "math"})
        self.assertEqual(response.status_code, 200)
        question = response.json()[0]
        self.assertNotIn("answers", question)
        self.assertNotIn("source_file", question)
        question_id = question["id"]
        grade = self.client.post(
            "/quiz/grade",
            json={
                "answers": [
                    {"question_id": question_id, "selected_answers": ["C", "A"]}
                ]
            },
        )
        self.assertEqual(grade.status_code, 200)
        self.assertEqual(
            grade.json(),
            {
                "score": 1,
                "total": 1,
                "results": [
                    {"question_id": question_id, "correct": True, "answers": ["A", "C"]}
                ],
            },
        )
        wrong = self.client.post(
            "/quiz/grade",
            json={"answers": [{"question_id": question_id, "selected_answers": ["A"]}]},
        )
        self.assertEqual(wrong.json()["score"], 0)
        legacy = self.client.get("/quiz/generate").json()[0]
        self.assertEqual(legacy["answers"], ["A", "C"])
        self.assertEqual(legacy["id"], question_id)

    def test_quiz_filters_apply_to_both_delivery_contracts(self):
        for endpoint in ("/quiz/questions", "/quiz/generate"):
            self.assertEqual(
                self.client.get(endpoint, params={"subject": "other"}).json(), []
            )
            self.assertEqual(
                self.client.get(endpoint, params={"num_questions": 0}).status_code,
                422,
            )

    def test_invalid_submissions(self):
        question_id = self.client.get("/quiz/questions").json()[0]["id"]
        self.assertEqual(
            self.client.post("/quiz/grade", json={"answers": []}).status_code, 422
        )
        answer = {"question_id": question_id, "selected_answers": ["A"]}
        self.assertEqual(
            self.client.post(
                "/quiz/grade", json={"answers": [answer, answer]}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/quiz/grade",
                json={
                    "answers": [{"question_id": question_id, "selected_answers": ["Z"]}]
                },
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/quiz/grade",
                json={"answers": [{"question_id": 999999, "selected_answers": []}]},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get("/quiz/questions", params={"num_questions": 0}).status_code,
            422,
        )


class AuthoredFormAPITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DatabaseManager(str(Path(self.tmp.name) / "forms.db"))
        self.addCleanup(self.store.close)
        self.token = "secret-" + "x" * 32
        self.app = main.create_app(
            main.Settings(admin_token=self.token), services=main.Services(self.store)
        )
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.document = {
            "schema_version": 2,
            "id": "intake",
            "title": "Intake",
            "fields": [{"id": "name", "type": "text", "prompt": "Name?"}],
        }

    def test_authored_lifecycle_and_pagination(self):
        self.assertEqual(self.client.get("/api/v1/forms").status_code, 401)
        self.assertEqual(self.client.get("/quiz/questions").status_code, 404)
        created = self.client.post(
            "/api/v1/forms", json=self.document, headers=self.headers
        )
        self.assertEqual(created.status_code, 201)
        item = created.json()
        self.assertEqual(item["state"], "draft")
        self.assertEqual(
            self.client.get(created.headers["location"], headers=self.headers).json(),
            item,
        )
        duplicate = self.client.post(
            "/api/v1/forms", json=self.document, headers=self.headers
        )
        self.assertEqual(duplicate.json()["revision"], item["revision"])
        publication = self.client.post(
            created.headers["location"] + "/publication", headers=self.headers
        )
        self.assertEqual(publication.status_code, 201)
        self.assertEqual(publication.json()["state"], "published")
        self.assertEqual(
            self.client.post(
                "/api/v1/forms", json=self.document, headers=self.headers
            ).json()["state"],
            "published",
        )
        second = dict(self.document, id="other")
        self.assertEqual(
            self.client.post(
                "/api/v1/forms", json=second, headers=self.headers
            ).status_code,
            201,
        )
        first = self.client.get("/api/v1/forms?limit=1", headers=self.headers).json()
        self.assertIsNotNone(first["next_cursor"])
        last = self.client.get(
            "/api/v1/forms",
            params={"limit": 1, "cursor": first["next_cursor"]},
            headers=self.headers,
        ).json()
        self.assertNotEqual(first["items"][0]["form_id"], last["items"][0]["form_id"])
        self.assertIsNone(last["next_cursor"])
        self.assertEqual(
            self.client.get("/api/v1/forms?cursor=!", headers=self.headers).status_code,
            422,
        )

    def test_limits_and_invalid_resources(self):
        self.assertEqual(
            self.client.post(
                "/api/v1/forms", json=[], headers=self.headers
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/forms/no/revisions/no", headers=self.headers
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/forms/no/revisions/no/publication", headers=self.headers
            ).status_code,
            404,
        )
        response = self.client.post(
            "/api/v1/forms", content=b"x" * (1024 * 1024 + 1), headers=self.headers
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"]["code"], "body_too_large")

    def test_startup_requires_token(self):
        with self.assertRaises(RuntimeError):
            with TestClient(
                main.create_app(main.Settings(), services=main.Services(self.store))
            ):
                pass

    def test_default_database_path_is_captured_before_startup(self):
        with patch.dict(
            "os.environ", {"QUESTIONAIR_ADMIN_TOKEN": self.token}, clear=True
        ):
            app = main.create_app()
        with (
            patch.dict(
                "os.environ", {"QUESTIONAIR_DB": "/changed/after/construction.db"}
            ),
            patch("backend.main.DatabaseManager", return_value=self.store) as manager,
        ):
            with TestClient(app):
                manager.assert_called_once_with("data/qcm_database.db")
