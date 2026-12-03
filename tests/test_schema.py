import unittest
import json
from pathlib import Path

from questionair.schema import FieldRegistry

from questionair.errors import AnswerError, DefinitionError
from questionair.forms import Form


class SchemaTests(unittest.TestCase):
    def test_v1_round_trip_and_routes(self):
        data = [
            {
                "id": "a.b",
                "type": "single",
                "prompt": "Pick",
                "choices": ["Other [specify]"],
                "routes": {"Other [specify]": None},
            }
        ]
        form = Form(data)
        self.assertEqual(
            Form(form.to_dict()).validate({"a.b": "Other [specify]"}),
            {"a.b": "Other [specify]"},
        )

    def test_v2_constraints_and_optional(self):
        doc = {
            "schema_version": 2,
            "id": "sample",
            "title": "Sample",
            "fields": [
                {
                    "id": "age",
                    "type": "integer",
                    "prompt": "Age",
                    "constraints": {"min": 18},
                },
                {
                    "id": "name",
                    "type": "text",
                    "prompt": "Name",
                    "required": False,
                    "default": "Ada",
                },
            ],
        }
        form = Form(doc)
        session = form.session()
        with self.assertRaises(AnswerError):
            session.submit(17)
        session.submit(18)
        session.skip()
        self.assertEqual(session.snapshot(), {"age": 18})
        self.assertEqual(Form(form.to_dict()).revision, form.revision)

    def test_v2_choices_and_public_secrets(self):
        doc = {
            "schema_version": 2,
            "id": "quiz",
            "title": "Quiz",
            "fields": [
                {
                    "id": "q",
                    "type": "single",
                    "prompt": "Q",
                    "choices": [{"value": "a.b", "label": "A"}],
                }
            ],
        }
        form = Form(doc)
        self.assertEqual(form.fields[0].choices["a.b"], "A")
        self.assertEqual(form.validate({"q": "a.b"}), {"q": "a.b"})
        self.assertNotIn("assessment", form.to_public())
        with self.assertRaises(DefinitionError):
            Form({**doc, "id": "bad.id"})

    def test_new_scalar_types(self):
        fields = [
            {"id": k, "type": k, "prompt": k}
            for k in ("number", "boolean", "date", "rating")
        ]
        form = Form(
            {"schema_version": 2, "id": "scalars", "title": "Scalars", "fields": fields}
        )
        self.assertEqual(
            form.validate(
                {"number": 1.5, "boolean": True, "date": "2026-02-28", "rating": 5}
            )["rating"],
            5,
        )
        for value in (float("nan"), True):
            with self.assertRaises(AnswerError):
                form.session().submit(value)

    def test_compiles_repeat_visibility_calculation_pages_and_locales(self):
        document = json.loads(
            (Path(__file__).parent / "fixtures" / "v2-intake.json").read_text()
        )
        form = Form(document)
        self.assertEqual(
            form.revision,
            "5405ed78869dc71ee9938d61c4e9886526708ff20aed6152cc9417bda4d4e3b7",
        )
        household = form.fields[3]
        self.assertTrue(household.visible_when.evaluate({"sharing": True}))
        self.assertEqual(
            form.fields[4].expression.evaluate(
                {"household": [{"birthday": "2000-01-01"}]}
            ),
            1,
        )
        translated = form.session_fields("fr", 42)
        self.assertEqual(translated[3].fields[0].prompt, "Date de naissance")
        with self.assertRaises(AnswerError) as error:
            household.normalize([{"birthday": "2026-02-30"}], {"sharing": True})
        self.assertEqual(error.exception.path, "household[0].birthday")
        document["pages"][0]["field_ids"].reverse()
        with self.assertRaises(DefinitionError):
            Form(document)

    def test_registry_custom_normalization_and_choice_order(self):
        class Postal:
            def compile(self, spec):
                return None

            def validate(self, value, compiled):
                if isinstance(value, dict) and set(value) == {"postal"}:
                    value = value["postal"]
                if not isinstance(value, str) or not value.isdigit():
                    raise ValueError("invalid postal code")
                return {"postal": value}

            def json_schema(self):
                return {"type": "string"}

        registry = FieldRegistry().with_type("postal", Postal())
        with self.assertRaises(ValueError):
            registry.with_type("text", Postal())
        doc = {
            "schema_version": 2,
            "id": "test",
            "title": "Test",
            "fields": [
                {"id": "zip", "type": "postal", "prompt": "Postal"},
                {
                    "id": "pick",
                    "type": "single",
                    "prompt": "Pick",
                    "shuffle_choices": True,
                    "choices": [{"value": str(n), "label": str(n)} for n in range(8)],
                },
            ],
        }
        form = Form(doc, registry=registry)
        self.assertEqual(form.fields[0].normalize("123"), {"postal": "123"})
        with self.assertRaises(AnswerError):
            form.fields[0].normalize("bad")
        self.assertEqual(
            list(form.session_fields(seed=2)[1].choices),
            list(form.session_fields(seed=2)[1].choices),
        )

    def test_multiple_default_is_copied_and_submittable(self):
        form = Form(
            {
                "schema_version": 2,
                "id": "test",
                "title": "Test",
                "fields": [
                    {
                        "id": "pick",
                        "type": "multiple",
                        "prompt": "Pick",
                        "choices": [{"value": "a", "label": "A"}],
                        "default": ["a"],
                    }
                ],
            }
        )
        session = form.session()
        default = session.current.default
        default.append("changed")
        self.assertEqual(session.current.default, ["a"])
        session.submit(session.current.default)
        self.assertEqual(session.snapshot(), {"pick": ["a"]})
