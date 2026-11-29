#!/usr/bin/env python3
"""Self-check for uptime.verify(): no network, no fixtures on disk, stdlib only.

The case that earned this file: five Laravel services declare `/up`, answer 200 with the
framework's own health page, and were recorded as `verified: false` — the monitor could not
tell that page from an HTML landing page. Both directions are asserted here.
"""
import ast
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uptime  # noqa: E402

LARAVEL_PAGE = ('<!DOCTYPE html>\n<html lang="en"><head><title>CMS IvanMD</title></head>'
                '<body><h1>Application up</h1></body></html>')
LANDING = '<!DOCTYPE html>\n<html><head><title>IVAI</title></head><body>Beranda</body></html>'

CASES = [
    # (name, code, body, expected verified, expected app_status)
    ("laravel health page", 200, LARAVEL_PAGE, True, "up"),
    ("laravel marker, upper case", 200, LARAVEL_PAGE.upper(), True, "up"),
    ("laravel marker on a 500", 500, LARAVEL_PAGE, False, None),
    ("html landing page", 200, LANDING, False, None),
    ("json status", 200, '{"status":"ok"}', True, "ok"),
    ("json status degraded", 200, '{"status":"degraded"}', True, "degraded"),
    ("fastapi status_code", 200, '{"status_code":200,"detail":"Sehat"}', True, "200"),
    ("empty body", 200, "", False, None),
    ("json list is not a health contract", 200, "[1,2]", False, None),
]


def main():
    failed = 0
    for name, code, body, want_ok, want_status in CASES:
        got_ok, got_status = uptime.verify(code, body)
        if got_ok != want_ok or got_status != want_status:
            failed += 1
            print(f"FAIL {name}: verify({code}) -> ({got_ok}, {got_status!r}), "
                  f"want ({want_ok}, {want_status!r})")
    # The duplicate-definition case: `verify` was pasted into this module twice, so the copy with
    # the type annotation was dead and Python ran the second, staler one. A silent shadow like that
    # is invisible to every assertion above, because both copies agreed.
    tree = ast.parse(Path(uptime.__file__).read_text(encoding="utf-8"))
    names = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        failed += 1
        print(f"FAIL duplicate top-level definitions: {dupes}")
    print(f"cases: {len(CASES) + 1}, failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
