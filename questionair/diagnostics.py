"""Conservative static warnings for compiled questionnaire definitions."""


def diagnostics(form):
    """Return warnings with stable codes and authored-document paths."""
    document = form.to_dict()
    if not isinstance(document, dict):
        return []
    warnings = []

    def warn(code, path, message):
        warnings.append(
            {"code": code, "path": path, "message": message, "severity": "warning"}
        )

    reachable = {0}
    for index, field in enumerate(form.fields):
        if index not in reachable:
            warn(
                "unreachable_field",
                f"fields[{index}]",
                "Field is unreachable by static routes",
            )
            continue
        if field.kind == "single":
            reachable.update(
                field.routes.get(value, index + 1) for value in field.choices
            )
            if not field.required or field.visible_when is not None:
                reachable.add(index + 1)
        else:
            reachable.add(index + 1)

    def translations(fields, entries, locale, prefix=""):
        for field in fields:
            key = f"{prefix}.{field.id}" if prefix else field.id
            entry = entries.get(key, {})
            for name in ("prompt", "help", "placeholder"):
                if getattr(field, name) is not None and name not in entry:
                    warn(
                        "missing_translation",
                        f"locales.{locale}.fields.{key}.{name}",
                        "Missing translated text",
                    )
            choices = entry.get("choices", {})
            for value in field.choices:
                for name in ("label", "help"):
                    if (
                        name == "label" or value in field.choice_help
                    ) and name not in choices.get(value, {}):
                        warn(
                            "missing_translation",
                            f"locales.{locale}.fields.{key}.choices.{value}.{name}",
                            "Missing translated choice text",
                        )
            translations(field.fields, entries, locale, key)

    for locale, overlay in document["locales"].items():
        if "title" not in overlay:
            warn(
                "missing_translation",
                f"locales.{locale}.title",
                "Missing translated title",
            )
        translations(form.fields, overlay.get("fields", {}), locale)
    return warnings
