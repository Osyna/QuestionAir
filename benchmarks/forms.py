"""Run on synthetic definitions only: python -m benchmarks.forms."""

import platform
import sqlite3
import time
import tracemalloc
from statistics import median

from questionair.forms import Form


def measure(label, operation):
    operation()
    elapsed, memory = [], []
    for _ in range(5):
        tracemalloc.start()
        try:
            start = time.perf_counter_ns()
            operation()
            elapsed.append((time.perf_counter_ns() - start) / 1e6)
            memory.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    print(f"{label}: median {median(elapsed):.3f} ms; peak {median(memory):.0f} bytes")


def versions():
    print(
        f"Python {platform.python_version()}, SQLite {sqlite3.sqlite_version}, warm-up + 5 traced trials"
    )


def main():
    versions()
    fields = [{"id": f"f{i}", "type": "integer", "prompt": str(i)} for i in range(1000)]
    measure("compile 1000 legacy fields", lambda: Form(fields))
    flat = Form(fields[:100])
    measure("submit 100 flat fields", lambda: flat.collect(lambda _: 1))
    conditional = Form(
        {
            "schema_version": 2,
            "id": "fanout",
            "title": "Fan-out",
            "fields": [
                fields[0],
                *[
                    {**field, "visible_when": {"field": "f0", "op": "eq", "value": 1}}
                    for field in fields[1:100]
                ],
            ],
        }
    )
    measure(
        "submit 100 fields with 99 dependents", lambda: conditional.collect(lambda _: 1)
    )


if __name__ == "__main__":
    main()
