"""Run from the checkout with python -m benchmarks.bank. Uses disposable databases."""

from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from questionair.bank import DatabaseManager
from questionair.model import Question
from benchmarks.forms import measure as sample, versions


def measure():
    question = Question(
        "math",
        ["algebra"],
        "q",
        "Select algebra",
        "QCM",
        {"A": "one", "B": "two"},
        ["A"],
        "bench",
        "2026-01-01",
    )
    count = 250
    timings = {False: [], True: []}
    with TemporaryDirectory() as directory:
        for trial in range(6):
            for batch in (bool(trial % 2), not bool(trial % 2)):
                bank = DatabaseManager(Path(directory) / f"{trial}-{batch}.db")
                start = perf_counter()
                if batch:
                    bank.insert_questions(question for _ in range(count))
                else:
                    for _ in range(count):
                        bank.insert_question(question)
                if trial:
                    timings[batch].append(1000 * (perf_counter() - start))
                assert bank.get_stats()["total_questions"] == count
    print(
        f"{count} SQLite inserts, median of 5: individual {median(timings[False]):.2f} ms; one batch {median(timings[True]):.2f} ms"
    )
    bank = DatabaseManager(":memory:")
    try:
        sample(
            "batch 250 in memory",
            lambda: bank.insert_questions(question for _ in range(count)),
        )
    finally:
        bank.close()
    bank = DatabaseManager(":memory:")
    try:
        bank.insert_questions(question for _ in range(10_000))
        sample(
            f"search 10000, page 25 ({bank.search_backend})",
            lambda: bank.search_page(
                "algebra", subject="math", tags=["algebra"], limit=25
            ),
        )
        sample(
            "sample 25 of 10000, seed 1",
            lambda: bank.select_questions(
                {"subject": "math", "tags": ["algebra"]}, count=25, seed=1
            ),
        )
    finally:
        bank.close()


if __name__ == "__main__":
    versions()
    measure()
