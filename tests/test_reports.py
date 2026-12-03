import csv
import io
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from questionair.bank import DatabaseManager
from questionair.errors import DefinitionError
from questionair.reporting import analytics, export_rows, results


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = DatabaseManager(str(Path(self.tmp.name) / "bank.db"))
        self.addCleanup(self.store.close)
        self.reconciled = []

        class Services:
            store = self.store
            clock = staticmethod(lambda: "now")
            from questionair.forms import Form

            compile_form = staticmethod(Form)

            def reconcile_expired(inner, now, *, form_id=None):
                self.reconciled.append((now, form_id))

        self.services = Services()
        with closing(self.store._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO forms VALUES (?, ?, ?, ?, ?)",
                ("f", "r", "{}", "published", "0"),
            )
            for id, status, answer, percentage in [
                ("a", "submitted", "=1+1", 50),
                ("b", "expired", {"x": ["v"]}, 100),
                ("c", "active", "no", None),
            ]:
                checkpoint = json.dumps({"answers": {"text": answer}})
                grade = (
                    json.dumps(
                        {
                            "grade": {
                                "earned": 1,
                                "possible": 2,
                                "percentage": percentage,
                                "passed": True,
                            }
                        }
                    )
                    if percentage is not None
                    else None
                )
                conn.execute(
                    "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        id,
                        "f",
                        "r",
                        "hash",
                        1,
                        status,
                        checkpoint,
                        None,
                        grade,
                        "2026",
                        "2026",
                        None,
                    ),
                )

    def test_pagination_and_counts(self):
        first = results(self.services, "f", limit=1)
        self.assertEqual([x["id"] for x in first["items"]], ["a"])
        second = results(self.services, "f", after=first["next_cursor"], limit=1)
        self.assertEqual([x["id"] for x in second["items"]], ["b"])
        self.assertIsNone(second["next_cursor"])
        with self.assertRaises(DefinitionError):
            results(self.services, "f", after="invalid!")
        report = analytics(self.services, "f")
        self.assertEqual(report["counts"], {"active": 1, "submitted": 1, "expired": 1})
        self.assertEqual(report["fields"]["text"]["responses"], 2)
        self.assertEqual(report["score_histogram"], [0, 0, 1, 0, 1])
        self.assertTrue(self.reconciled)

    def test_csv_and_jsonl_stream(self):
        rows = list(
            csv.DictReader(io.StringIO("".join(export_rows(self.services, "f", "csv"))))
        )
        self.assertEqual(rows[0]["answer"], "'=1+1")
        self.assertEqual(json.loads(rows[1]["answer"]), {"x": ["v"]})
        records = [
            json.loads(line) for line in export_rows(self.services, "f", "jsonl")
        ]
        self.assertEqual([row["id"] for row in records], ["a", "b"])
        self.assertEqual(records[0]["answers"]["text"], "=1+1")

    def test_empty_rates(self):
        report = analytics(self.services, "f", revision="missing")
        self.assertIsNone(report["completion_rate"])
        self.assertIsNone(report["mean_percentage"])

    def test_accuracy_uses_private_assessment_even_without_feedback(self):
        document = {
            "schema_version": 2,
            "id": "f",
            "title": "Quiz",
            "fields": [
                {
                    "id": "q",
                    "type": "single",
                    "prompt": "Q",
                    "choices": [
                        {"value": "A", "label": "A"},
                        {"value": "B", "label": "B"},
                    ],
                }
            ],
            "assessment": {"items": {"q": {"answers": ["A"]}}, "feedback": "none"},
        }
        with closing(self.store._connect()) as conn, conn:
            conn.execute(
                "UPDATE attempts SET assessment_json=?, checkpoint_json=? WHERE id='a'",
                (json.dumps(document), json.dumps({"answers": {"q": "A"}})),
            )
        field = analytics(self.services, "f")["fields"]["q"]
        self.assertEqual(
            (field["responses"], field["scored"], field["accuracy"]), (1, 1, 1)
        )

    def test_http_routes_require_admin_and_validate_format(self):
        from fastapi.testclient import TestClient
        from backend.main import Settings, create_app

        app = create_app(Settings(admin_token="x" * 32), services=self.services)
        with TestClient(app) as client:
            url = "/api/v1/forms/f/results"
            self.assertEqual(client.get(url).status_code, 401)
            headers = {"Authorization": "Bearer " + "x" * 32}
            response = client.get(url, headers=headers, params={"limit": 1})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["items"][0]["id"], "a")
            self.assertEqual(
                client.get(
                    "/api/v1/forms/f/exports", headers=headers, params={"format": "bad"}
                ).status_code,
                422,
            )

    def test_expiry_reconciles_once_before_reports_and_delete(self):
        from datetime import datetime, timedelta, timezone
        from questionair.services import Services

        now = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
        services = Services(self.store, clock=lambda: now[0])
        doc = {
            "schema_version": 2,
            "id": "timed",
            "title": "Timed",
            "fields": [
                {
                    "id": "q",
                    "type": "single",
                    "prompt": "Q",
                    "choices": [
                        {"value": "A", "label": "A"},
                        {"value": "B", "label": "B"},
                    ],
                }
            ],
            "assessment": {"items": {"q": {"answers": ["A"]}}, "time_limit_seconds": 1},
        }
        saved = services.save_form(doc)
        services.publish_form("timed", saved["revision"])
        attempt = services.start_attempt("timed")
        now[0] += timedelta(seconds=1)
        self.assertEqual(analytics(services, "timed")["counts"]["expired"], 1)
        self.assertEqual(results(services, "timed")["items"][0]["result"]["earned"], 0)
        list(export_rows(services, "timed", "jsonl"))
        with closing(self.store._connect()) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT version FROM attempts WHERE id=?", (attempt["id"],)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM attempt_events WHERE attempt_id=?",
                    (attempt["id"],),
                ).fetchone()[0],
                1,
            )
        services.delete_attempt(attempt["id"], attempt["token"])
        self.assertEqual(analytics(services, "timed")["counts"]["expired"], 0)
        with closing(self.store._connect()) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM attempt_events WHERE attempt_id=?",
                    (attempt["id"],),
                ).fetchone()[0],
                0,
            )
