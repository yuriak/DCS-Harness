"""Explicitly scoped unittest discovery for optional client suites."""

import argparse
import sys
import unittest


def stream(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from stream(test)
        else:
            yield test


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-s", required=True)
    parser.add_argument("-p", default="test*.py")
    parser.add_argument("-v", action="store_true")
    parser.add_argument("--exclude-client", action="append", default=[])
    args = parser.parse_args()

    def excluded(test):
        name = test.id().lower()
        return any(
            client in name
            or (client == "claude" and "two_bridges" in name)
            or (client == "codex" and "test_connected_native" in name)
            for client in args.exclude_client
        )

    tests = unittest.defaultTestLoader.discover(args.s, pattern=args.p)
    suite = unittest.TestSuite(t for t in stream(tests) if not excluded(t))
    return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
