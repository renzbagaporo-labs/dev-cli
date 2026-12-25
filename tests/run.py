#!/usr/bin/env python3
"""Usage: tests/run.py [pattern]

Runs the tests in tests/test_*.py, or the files matching pattern. Most tests
wait on git, tmux or dev itself, so each test method runs in a thread of its
own, TEST_WORKERS at a time (default 6). Prints a line per test as it
finishes, then every failure in full, and exits 1 if any test failed.
`python3 -m unittest discover -s tests` runs the same tests one at a time.
"""

import os
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def run(test):
    result = unittest.TestResult()
    start = time.monotonic()
    test.run(result)
    return test, result, time.monotonic() - start


def main():
    pattern = sys.argv[1] if len(sys.argv) > 1 else "test_*.py"
    sys.path.insert(0, str(HERE))
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern=pattern, top_level_dir=str(HERE))
    tests = list(flatten(suite))
    # A module that failed to import shows up as a test that raises.
    workers = int(os.environ.get("TEST_WORKERS", "6"))
    problems = []
    counts = {"ok": 0, "FAIL": 0, "skip": 0}
    start = time.monotonic()
    with ThreadPoolExecutor(workers) as pool:
        for future in as_completed([pool.submit(run, test) for test in tests]):
            test, result, seconds = future.result()
            failed = result.failures + result.errors
            status = "FAIL" if failed else "skip" if result.skipped else "ok"
            counts[status] += 1
            reason = f" ({result.skipped[0][1]})" if status == "skip" else ""
            print(f"{status:4}  {test.id()}  {seconds:.1f}s{reason}", flush=True)
            problems += failed
    for test, trace in problems:
        print(f"\n{'=' * 70}\nFAIL: {test.id()}\n{'-' * 70}\n{trace}")
    print(f"\n{len(tests)} tests in {time.monotonic() - start:.0f}s: "
          f"{counts['ok']} ok, {counts['FAIL']} failed, {counts['skip']} skipped")
    sys.exit(1 if problems or not tests else 0)


if __name__ == "__main__":
    main()
