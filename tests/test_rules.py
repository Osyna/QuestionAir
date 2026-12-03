import unittest

from questionair.errors import DefinitionError
from questionair.rules import compile_calculation, compile_condition


class RuleTests(unittest.TestCase):
    def test_conditions_and_missing_values(self):
        types = {"a": "boolean", "tags": "multiple", "word": "text"}
        condition = compile_condition(
            {
                "all": [
                    {"field": "a", "op": "eq", "value": True},
                    {
                        "any": [
                            {"field": "tags", "op": "contains", "value": "x"},
                            {"not": {"field": "word", "op": "answered"}},
                        ]
                    },
                ]
            },
            types,
        )
        self.assertEqual(condition.dependencies, ("a", "tags", "word"))
        self.assertTrue(condition.evaluate({"a": True}))
        self.assertFalse(condition.evaluate({"a": True, "word": "yes"}))
        self.assertTrue(condition.evaluate({"a": True, "word": "yes", "tags": ("x",)}))
        for op in ("eq", "ne", "in", "contains", "answered"):
            spec: dict[str, object] = {"field": "a", "op": op}
            if op != "answered":
                spec["value"] = [True] if op == "in" else True
            self.assertFalse(compile_condition(spec, types).evaluate({}))
        self.assertFalse(
            compile_condition({"field": "a", "op": "eq", "value": 1}, types).evaluate(
                {"a": True}
            )
        )

    def test_invalid_conditions(self):
        for spec in (
            {"field": "later", "op": "answered"},
            {"field": "a", "op": "eq"},
            {"field": "a", "op": "answered", "value": 1},
            {"field": "a", "op": "in", "value": 1},
            {"all": []},
            {"not": {}},
            {"field": "a", "op": "eq", "value": float("nan")},
            {"field": "a", "op": "eq", "value": 1, "extra": 1},
        ):
            with self.subTest(spec=spec), self.assertRaises(DefinitionError):
                compile_condition(spec, {"a": "integer"})

    def test_calculations(self):
        types = {"a": "integer", "b": "number", "items": "repeat", "tags": "multiple"}
        total = compile_calculation({"op": "sum", "fields": ["a", "b"]}, types)
        self.assertEqual(total.dependencies, ("a", "b"))
        self.assertIsNone(total.evaluate({"a": 2}))
        self.assertEqual(total.evaluate({"a": 2, "b": 3.5}), 5.5)
        self.assertEqual(
            compile_calculation(
                {"op": "multiply", "fields": ["a", "b"]}, types
            ).evaluate({"a": 2, "b": 3}),
            6,
        )
        count = compile_calculation({"op": "count", "fields": ["items", "tags"]}, types)
        self.assertEqual(count.evaluate({"items": [{}, {}]}), 2)

    def test_calculation_rejects_bad_references_types_and_shapes(self):
        for spec in (
            {"op": "sum", "fields": []},
            {"op": "sum", "fields": ["future"]},
            {"op": "sum", "fields": ["items"]},
            {"op": "count", "fields": ["a"]},
            {"op": "divide", "fields": ["a"]},
            {"op": "sum", "fields": "a"},
            {"op": "sum", "fields": ["a"], "extra": 1},
        ):
            with self.subTest(spec=spec), self.assertRaises(DefinitionError):
                compile_calculation(spec, {"a": "integer", "items": "repeat"})

    def test_scoped_references_and_immutable_literals(self):
        literal = ["a"]
        rule = compile_condition(
            {"field": "sibling", "op": "in", "value": literal},
            {"parent": "text", "sibling": "text"},
        )
        literal.append("b")
        self.assertFalse(rule.evaluate({"sibling": "b"}))
        with self.assertRaises(DefinitionError):
            compile_condition(
                {"field": "other_group.child", "op": "answered"},
                {"parent": "text", "sibling": "text"},
            )


if __name__ == "__main__":
    unittest.main()
