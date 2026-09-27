"""The oracle package is imported as `oracle` by its tests; the differential and
metamorphic suites carry the `oracle` marker and run only when KNORIA_ORACLE=1."""

import sys
from pathlib import Path

_TESTS = str(Path(__file__).resolve().parent.parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "oracle: the M0 differential and metamorphic suites (run with KNORIA_ORACLE=1)",
    )
