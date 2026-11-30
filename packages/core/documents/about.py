"""What a document read by code is about, in the project's language: one small model call.

A web page of a structured tier (core.web.structured: knowledge base articles, FAQs,
references) is read without a model, its summary its title and first lines in the page's
own language. A person asking in the project's language finds it only by the meaning of
those words: on the largest project's pages (2026-11-29, docs/local/architecture/ontology-12), 33 of
79 were English summaries with no entity, and held-out questions about them found the page
first 4 times in 12. Two sentences of what it is about and the names it is about, written
by a small model in the project's language, are its summary: what its card and its
passages' context are found by (application.documents.document_search), and what a person
reads of it. Nothing it says is a statement: the page's statements stay its own lines.
"""

import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from core.documents.model import Segment
from core.documents.pages import Converse
from core.languages import LANGUAGE_NAMES
from core.prompts import text
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-about-1"
TOOL = "record_about"
# The document's text the call reads: its beginning, where such a page says what it is.
ABOUT_CHARS = 6_000
ANSWER_TOKENS = 1_000
MOST_NAMES = 20


class About(BaseModel):
    summary: str = Field(description="What the document is about, two sentences")
    # Not bounded in the schema: a long list is cut here, not refused (a FAQ page names
    # its every product, 2026-11-29).
    names: list[str] = Field(
        default=[],
        description=f"The names it is about, at most {MOST_NAMES}, the most central first, "
        "copied exactly as the document writes them",
    )


class AboutFailed(RuntimeError):
    pass


def request(title: str, segments: list[Segment], model: str, language: str) -> dict[str, Any]:
    """The Converse request saying what the document titled `title` is about."""
    words = "\n\n".join(s.text for s in segments)[:ABOUT_CHARS]
    schema = About.model_json_schema()
    schema.pop("title", None)
    return {
        "modelId": model,
        "system": [
            {"text": text("documents/about/system").format(language=LANGUAGE_NAMES[language][0])},
            BLOCK,
        ],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"text": json.dumps({"title": title, "text": words}, ensure_ascii=False)}
                ],
            }
        ],
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record what the document is about.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        "inferenceConfig": {"maxTokens": ANSWER_TOKENS},
    }


def about(
    title: str, segments: list[Segment], converse: Converse, model: str, language: str
) -> str:
    """The document's summary as its words say what it is about: the two sentences, then
    its names (a name the document does not write is left out)."""
    said = "\n\n".join(s.text for s in segments)
    error = ""
    for _ in range(2):
        response = converse(**request(title, segments, model, language))
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                try:
                    found = About.model_validate(block["toolUse"]["input"])
                except ValidationError as invalid:
                    error = str(invalid)[:300]
                    continue
                names = [n.strip() for n in found.names if n.strip() and n.strip() in said]
                names = list(dict.fromkeys(names))[:MOST_NAMES]
                return "\n".join(x for x in (found.summary.strip(), " · ".join(names)) if x)
        error = error or "no tool call"
    raise AboutFailed(f"what the document is about was not said: {error}")
