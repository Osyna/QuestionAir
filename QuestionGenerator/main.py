import argparse
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate multiple-choice questions from Markdown files."
    )
    parser.add_argument(
        "input", type=Path, help="Markdown file or directory to scan recursively"
    )
    parser.add_argument("--model", default="llama3.1:latest", help="Ollama chat model")
    parser.add_argument(
        "--count",
        type=int,
        choices=range(1, 26),
        default=5,
        metavar="1..25",
        help="questions per file (default: 5)",
    )
    parser.add_argument(
        "--language", default="French", help="question language (default: French)"
    )
    parser.add_argument(
        "--review",
        action="store_true",
        help="stage candidates for review instead of inserting them",
    )
    args = parser.parse_args(argv)
    if not args.input.exists():
        parser.error(f"input does not exist: {args.input}")
    if not args.language.strip():
        parser.error("language must not be empty")
    from .qcm_generator import QCMGenerator

    return (
        0
        if QCMGenerator(
            model=args.model, count=args.count, language=args.language
        ).process_folder(str(args.input), review=args.review)
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
