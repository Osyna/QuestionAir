import unittest

from questionair.errors import DefinitionError
from questionair.schema import FieldRegistry
from questionair.services import Services


def definition(index):
    return {
        "schema_version": 2,
        "id": f"form_{index}",
        "title": "Test",
        "fields": [{"id": "answer", "type": "text", "prompt": "Answer"}],
    }


class ServiceCacheTests(unittest.TestCase):
    def test_cache_is_bounded_lru_and_instance_local(self):
        services = Services(None)
        first = services.compile_form(definition(0))
        second = services.compile_form(definition(1))
        for index in range(2, 128):
            services.compile_form(definition(index))
        self.assertIs(services.compile_form(definition(0)), first)
        services.compile_form(definition(128))
        self.assertIs(services.compile_form(definition(0)), first)
        self.assertIsNot(services.compile_form(definition(1)), second)
        self.assertIsNot(Services(None).compile_form(definition(0)), first)
        with self.assertRaises(DefinitionError):
            services.compile_form(
                {**definition(0), "fields": tuple(definition(0)["fields"])}
            )

    def test_registry_and_invalid_input(self):
        class Postal:
            def compile(self, spec):
                return None

            def validate(self, value, compiled):
                return value

            def json_schema(self):
                return {"type": "string"}

        registry = FieldRegistry().with_type("postal", Postal())
        doc = definition(0)
        doc["fields"][0]["type"] = "postal"
        services = Services(None, registry=registry)
        self.assertEqual(services.compile_form(doc).fields[0].kind, "postal")
        original = services.compile_form(doc)
        services.registry = FieldRegistry().with_type("postal", Postal())
        self.assertIsNot(services.compile_form(doc), original)
        with self.assertRaises(DefinitionError):
            Services(None).compile_form(doc)
        with self.assertRaises(DefinitionError):
            services.compile_form({**doc, "bad": True})
