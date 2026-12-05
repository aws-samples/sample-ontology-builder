"""The most characters a person's question may have, and their own words answering a
question asked back: one product input limit for the screen, the API and the MCP tools.

The number is kept in question_limit.json, which the web reads too
(apps/web/src/lib/question-limit.ts), so the screen cannot allow more or less than the API
takes. It counts characters (code points) after the surrounding spaces are stripped, as
the API's validation does. Model output lengths and run budgets are not this.
"""

import json
from pathlib import Path

QUESTION_CHARACTERS: int = int(
    json.loads(Path(__file__).with_name("question_limit.json").read_text("utf-8"))["characters"]
)
