import sys
from pathlib import Path

# Share only the repository's Athena/Trino-to-DuckDB execution adapter.
_TESTS = str(Path(__file__).resolve().parent.parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)
