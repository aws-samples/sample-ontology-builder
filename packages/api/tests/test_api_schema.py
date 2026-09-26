import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from api_types import SCHEMA, schema  # noqa: E402


def test_the_web_app_reads_the_schema_the_api_serves():
    committed = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(schema())), "run: mise run api-types"
