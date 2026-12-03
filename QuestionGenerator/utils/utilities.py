from pathlib import Path


def scan_folder(path: str):
    input_path = Path(path)
    if input_path.is_file():
        return [str(input_path)] if input_path.suffix.lower() == ".md" else []
    if not input_path.is_dir():
        return []
    return sorted(
        str(file)
        for file in input_path.rglob("*")
        if file.is_file() and file.suffix.lower() == ".md"
    )


def read_markdown(file_path: str):
    try:
        return Path(file_path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"Error reading file {file_path}: {exc}")
        return None
