import argparse
import json
import sqlite3
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from .bank import DatabaseManager
from .diagnostics import diagnostics
from .discovery import search
from .errors import QuestionAirError
from .forms import Form
from .history import import_progress
from .interchange import archive_export, archive_import, question_record, records


_SKIP = object()


def describe(error):
    if isinstance(error, QuestionAirError):
        return f"{error.code} ({error.path or '$'}): {error}"
    return str(error)


def save_checkpoint(path, session):
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(session.checkpoint(), stream, ensure_ascii=False, allow_nan=False)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def ask(field, locale):
    french = locale == "fr"
    print(field.prompt, file=sys.stderr)
    if field.help:
        print(field.help, file=sys.stderr)
    if field.has_default:
        print(
            ("Valeur proposée : " if french else "Suggested: ")
            + json.dumps(field.default, ensure_ascii=False),
            file=sys.stderr,
        )
    if field.choices:
        print(
            " | ".join(
                f"{key}: {label}" if key != label else key
                for key, label in field.choices.items()
            ),
            file=sys.stderr,
        )
    if not field.required:
        print(
            "Entrée pour ignorer." if french else "Press Enter to skip.",
            file=sys.stderr,
        )
    if field.kind in {"multiple", "repeat"}:
        print(
            "Saisissez un tableau JSON." if french else "Enter a JSON array.",
            file=sys.stderr,
        )
    raw = input()
    if not raw and not field.required:
        return _SKIP
    if field.kind in {"rating", "integer"}:
        return int(raw)
    if field.kind in {"number", "boolean", "multiple", "repeat"}:
        return json.loads(raw)
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(prog="questionair")
    parser.add_argument(
        "--db",
        help="SQLite bank path (default: QUESTIONAIR_DB or data/qcm_database.db)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "import", help="append a JSON Lines file in one transaction"
    ).add_argument("file", type=Path)
    commands.add_parser("export", help="write all questions as JSON Lines to stdout")
    commands.add_parser("stats", help="show bank statistics")
    commands.add_parser(
        "archive-export", help="write a versioned bank archive to stdout"
    )
    commands.add_parser(
        "archive-import", help="import a versioned bank archive"
    ).add_argument("file", type=Path)
    lint = commands.add_parser(
        "form-lint", help="validate a form and identify its revision"
    )
    lint.add_argument("file", type=Path)
    lint.add_argument("--json", action="store_true")
    browser = commands.add_parser(
        "bank-search", help="find questions by literal terms and exact tags"
    )
    browser.add_argument("query")
    browser.add_argument("--tag", action="append", default=[])
    browser.add_argument("--subject")
    browser.add_argument("--after")
    browser.add_argument("--limit", type=int, default=25)
    commands.add_parser(
        "progress-import", help="import legacy aggregate quiz history once"
    ).add_argument("file", type=Path)
    form = commands.add_parser(
        "form", help="run a branching form or validate a saved response"
    )
    form.add_argument("file", type=Path)
    form.add_argument(
        "--save", type=Path, help="atomically save after each accepted answer"
    )
    form.add_argument("--locale", help="choose a declared form locale")
    responses = form.add_mutually_exclusive_group()
    responses.add_argument(
        "--resume", type=Path, help="continue a saved partial response"
    )
    responses.add_argument(
        "--answers", type=Path, help="read responses from JSON instead of prompting"
    )
    args = parser.parse_args(argv)
    try:
        if args.command in {"form", "form-lint"}:
            try:
                questionnaire = Form(json.loads(args.file.read_text(encoding="utf-8")))
            except ValueError as error:
                if args.command != "form-lint" or not args.json:
                    raise
                print(
                    json.dumps(
                        {
                            "id": None,
                            "revision": None,
                            "valid": False,
                            "diagnostics": [
                                {
                                    "code": getattr(
                                        error, "code", "invalid_definition"
                                    ),
                                    "path": getattr(error, "path", None),
                                    "message": str(error),
                                    "severity": "error",
                                }
                            ],
                        }
                    )
                )
                parser.exit(1)
            if args.command == "form-lint":
                result = {
                    "id": questionnaire.id,
                    "revision": questionnaire.revision,
                    "valid": True,
                }
                findings = diagnostics(questionnaire)
                if args.json:
                    result["diagnostics"] = findings
                else:
                    for finding in findings:
                        print(
                            f"{finding['severity']} ({finding['path']}): {finding['message']}",
                            file=sys.stderr,
                        )
                print(json.dumps(result))
                return
            if args.answers:
                result = questionnaire.validate(
                    json.loads(args.answers.read_text(encoding="utf-8"))
                )
            else:
                if args.resume:
                    saved = json.loads(args.resume.read_text(encoding="utf-8"))
                    bound = (
                        isinstance(saved, dict)
                        and isinstance(saved.get("cursor"), dict)
                        and "revision" in saved
                    )
                    session = (
                        questionnaire.restore(saved)
                        if bound
                        else questionnaire.resume(saved)
                    )
                else:
                    session = questionnaire.session(locale=args.locale)
                while field := session.current:
                    try:
                        value = ask(field, session.locale)
                        if value is _SKIP:
                            session.skip()
                        else:
                            session.submit(value)
                    except ValueError as error:
                        if session.locale == "fr":
                            print(
                                f"{field.id}: réponse non valide ({getattr(error, 'code', 'invalid_answer')})",
                                file=sys.stderr,
                            )
                        else:
                            print(describe(error), file=sys.stderr)
                        continue
                    if args.save:
                        save_checkpoint(args.save, session)
                result = session.snapshot()
            print(json.dumps(result, ensure_ascii=False))
            return
        bank = DatabaseManager(args.db)
        if args.command == "import":
            bank.insert_questions(records(args.file))
        elif args.command == "export":
            for question in bank.iter_questions():
                print(json.dumps(question_record(question), ensure_ascii=False))
        elif args.command == "archive-export":
            archive_export(bank, sys.stdout.buffer)
        elif args.command == "archive-import":
            with args.file.open("rb") as stream:
                archive_import(bank, stream)
        elif args.command == "bank-search":
            print(
                json.dumps(
                    search(
                        bank,
                        args.query,
                        tags=args.tag,
                        subject=args.subject,
                        after=args.after,
                        limit=args.limit,
                    ),
                    ensure_ascii=False,
                )
            )
        elif args.command == "progress-import":
            print(json.dumps(import_progress(bank, args.file)))
        else:
            print(json.dumps(bank.get_stats(), ensure_ascii=False))
    except (OSError, EOFError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"questionair: {describe(error)}\n")


if __name__ == "__main__":
    main()
