import unittest
from types import SimpleNamespace

from questionair.errors import AnswerError, DefinitionError
from questionair.forms import Form
from questionair.scoring import compile_assessment, score


def make_form(assessment, fields=None):
    fields = fields or [
        {
            "id": "question",
            "type": "multiple",
            "prompt": "Q",
            "choices": [{"value": c, "label": c} for c in "ABC"],
        },
    ]
    form = Form({"schema_version": 2, "id": "quiz", "title": "Quiz", "fields": fields})
    return SimpleNamespace(
        fields=form.fields, assessment=compile_assessment(assessment, form.fields)
    )


def policy(**overrides):
    return {"items": {"question": {"answers": ["A", "C"], "points": 2}}, **overrides}


class ScoringTests(unittest.TestCase):
    def test_partial_and_exact(self):
        form = make_form(policy(mode="partial", pass_percent=50))
        for selected, earned in [
            (["A"], 1),
            (["A", "B", "C"], 1),
            (["B"], 0),
            (["A", "C"], 2),
        ]:
            with self.subTest(selected=selected):
                result = score(form, {"question": selected}).to_dict()
                self.assertEqual(result["earned"], earned)
                self.assertEqual(result["passed"], earned >= 1)
        exact = make_form(policy())
        self.assertEqual(score(exact, {"question": ["A"]}).earned, 0)
        self.assertEqual(score(exact, {"question": ["C", "A"]}).earned, 2)
        self.assertEqual(score(exact, {}).possible, 2)

    def test_large_weights_produce_finite_grades_or_reject_overflow(self):
        form = make_form(
            policy(items={"question": {"answers": ["A"], "points": 1e308}})
        )
        grade = score(form, {"question": ["A"]})
        self.assertEqual(grade.percentage, 100)
        fields = [
            {
                "id": field,
                "type": "single",
                "prompt": field,
                "choices": [{"value": "a", "label": "a"}],
            }
            for field in ("one", "two")
        ]
        with self.assertRaises(DefinitionError):
            make_form(
                {
                    "items": {
                        "one": {"answers": ["a"], "points": 1e308},
                        "two": {"answers": ["a"], "points": 1e308},
                    }
                },
                fields,
            )
        with self.assertRaises(DefinitionError):
            make_form(policy(items={"question": {"answers": ["A"], "points": 10**400}}))

    def test_hidden_and_routed_items_excluded(self):
        fields = [
            {
                "id": "control",
                "type": "single",
                "prompt": "Control",
                "choices": [
                    {"value": "go", "label": "Go"},
                    {"value": "skip", "label": "Skip"},
                ],
                "routes": {"skip": None},
            },
            {
                "id": "question",
                "type": "multiple",
                "prompt": "Q",
                "choices": [{"value": c, "label": c} for c in "ABC"],
                "visible_when": {"field": "control", "op": "eq", "value": "go"},
            },
        ]
        form = make_form(policy(), fields)
        grade = score(form, {"control": "skip"})
        self.assertEqual(
            (grade.possible, grade.percentage, grade.passed), (0, None, None)
        )
        self.assertEqual(score(form, {"control": "go"}).possible, 2)
        with self.assertRaises(AnswerError):
            score(form, {"control": "skip", "question": ["A"]})
        with self.assertRaises(AnswerError):
            score(form, {})
        self.assertEqual(score(form, {}, allow_incomplete=True).possible, 0)

    def test_feedback_and_invalid_answer(self):
        form = make_form(policy(feedback="none"))
        self.assertNotIn("items", score(form, {"question": ["A"]}).to_dict())
        self.assertEqual(score(form, {"question": ["A"]}).items[0][1:3], (0, 2))
        with self.assertRaises(AnswerError):
            score(form, {"question": ["bad"]})
        self.assertIsNone(
            score(SimpleNamespace(fields=form.fields, assessment=None), {})
        )

    def test_assessment_validation(self):
        base = policy()
        bad = [
            {},
            {"items": {}},
            policy(mode="bad"),
            policy(feedback="bad"),
            policy(pass_percent=-1),
            policy(pass_percent=101),
            policy(pass_percent=float("nan")),
            policy(time_limit_seconds=True),
            policy(time_limit_seconds=86401),
            {"items": {"question": {"answers": []}}},
            {"items": {"question": {"answers": ["A", "A"]}}},
            {"items": {"question": {"answers": ["D"]}}},
            {"items": {"question": {"answers": ["A"], "points": 0}}},
            {"items": {"question": {"answers": ["A"], "points": -1}}},
            {"items": {"question": {"answers": ["A"], "points": True}}},
            {"items": {"question": {"answers": ["A"], "points": float("inf")}}},
            {"items": {"unknown": {"answers": ["A"]}}},
            {**base, "extra": True},
        ]
        for assessment in bad:
            with (
                self.subTest(assessment=assessment),
                self.assertRaises(DefinitionError),
            ):
                make_form(assessment)

    def test_single_answer_and_shuffle_restrictions(self):
        fields = [
            {
                "id": "question",
                "type": "single",
                "prompt": "Q",
                "choices": [{"value": c, "label": c} for c in "ABC"],
            }
        ]
        with self.assertRaises(DefinitionError):
            make_form(policy(), fields)
        make_form(
            policy(items={"question": {"answers": ["A"]}}, shuffle_questions=True),
            fields,
        )
        fields[0]["routes"] = {"A": None}
        with self.assertRaises(DefinitionError):
            make_form(
                policy(items={"question": {"answers": ["A"]}}, shuffle_questions=True),
                fields,
            )


if __name__ == "__main__":
    unittest.main()
