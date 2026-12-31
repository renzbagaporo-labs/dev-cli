#!/usr/bin/env python3
"""Usage: tests/run.py [pattern]

Runs the tests in tests/test_*.py, or the files matching pattern. Most tests
wait on git, tmux or dev itself, so each test method runs in a thread of its
own, TEST_WORKERS at a time (default 6). Prints a line per test as it
finishes, with the failure in full, and exits 1 if any test failed. One that
takes longer than TEST_LIMIT seconds (default 300) fails with where it is, and
the run ends without it.
`python3 -m unittest discover -s tests` runs the same tests one at a time.
"""

import os
import sys
import threading
import time
import traceback
import unittest
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

HERE = Path(__file__).resolve().parent


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def run(test, running):
    result = unittest.TestResult()
    start = time.monotonic()
    running[test] = (threading.get_ident(), start)
    test.run(result)
    return test, result, time.monotonic() - start


def main():
    pattern = sys.argv[1] if len(sys.argv) > 1 else "test_*.py"
    sys.path.insert(0, str(HERE))
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern=pattern, top_level_dir=str(HERE))
    tests = list(flatten(suite))
    # A module that failed to import shows up as a test that raises.
    workers = int(os.environ.get("TEST_WORKERS", "6"))
    limit = float(os.environ.get("TEST_LIMIT", "300"))
    counts = {"ok": 0, "FAIL": 0, "skip": 0}
    running, stuck = {}, set()
    start = time.monotonic()

    def report(test, status, seconds, reason="", traces=()):
        counts[status] += 1
        print(f"{status:4}  {test.id()}  {seconds:.1f}s{reason}", flush=True)
        for trace in traces:
            print(f"{'-' * 70}\n{trace}\n{'-' * 70}", flush=True)

    pool = ThreadPoolExecutor(workers)
    left = {pool.submit(run, test, running): test for test in tests}
    while left.keys() - stuck:
        for future in wait(left.keys() - stuck, timeout=5, return_when=FIRST_COMPLETED).done:
            test, result, seconds = future.result()
            del left[future]
            failed = [trace for _, trace in result.failures + result.errors]
            status = "FAIL" if failed else "skip" if result.skipped else "ok"
            report(test, status, seconds, f" ({result.skipped[0][1]})" if status == "skip" else "", failed)
        for future in left.keys() - stuck:
            thread, since = running.get(left[future], (None, time.monotonic()))
            if not future.done() and time.monotonic() - since > limit:
                stuck.add(future)
                frame = sys._current_frames().get(thread)
                report(left[future], "FAIL", time.monotonic() - since, " (still running)",
                       ["".join(traceback.format_stack(frame))])
        if len(stuck) >= workers:  # None is left to run the others.
            break
    print(f"\n{len(tests)} tests in {time.monotonic() - start:.0f}s: "
          f"{counts['ok']} ok, {counts['FAIL']} failed, {counts['skip']} skipped", flush=True)
    os._exit(1 if counts["FAIL"] or len(left) > len(stuck) or not tests else 0)  # Not waiting for one that is stuck.


if __name__ == "__main__":
    main()
