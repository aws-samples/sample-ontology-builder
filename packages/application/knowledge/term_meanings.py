"""Whether two documents' definitions of one term mean the same: asked of the model on a
person's request (the documents' connections show the two wordings; a wording is not a
meaning), and kept by the two wordings, so it is asked once whoever asks again.

The model is given the term and both definitions as untrusted data, and records a verdict
(same, different or unclear) and its reason in the requested language. Nothing is decided
by it: it is shown beside the two wordings, the documents' words still the evidence.
"""

import json
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from application.artifacts import ArtifactStore
from core import prompts
from core.knowledge.proposal_identity import fingerprint
from core.response_language import ResponseLanguage

# Who calls the model here (adapters/tests/test_aws_calls): the API, on a person's asking.
RUNS_AS = {"TermMeanings": ("api",)}
VERSION = "term-meaning-1"
TOOL = "record_meaning"
LANGUAGES = {"en": "English", "ja": "Japanese", "ko": "Korean"}
# A definition is a statement's text: bounded as the graph shows it.
MOST_CHARS = 2000


class Meaning(BaseModel):
    verdict: Literal["same", "different", "unclear"]
    reason: str = Field(min_length=1, max_length=600)


class InvalidMeaning(ValueError):
    """The model answered with no verdict the tool's schema takes."""


def key(project: str, term: str, a: str, b: str, language: str) -> str:
    """Where a comparison is kept: by the term, both wordings (either order) and language."""
    pair = sorted([a.strip(), b.strip()])
    return (
        f"projects/{project}/knowledge/term-meanings/"
        f"{fingerprint([VERSION, term.strip(), pair, language])}.json"
    )


def request(model: str, term: str, a: str, b: str, language: ResponseLanguage) -> dict[str, Any]:
    """The Converse request a comparison sends (model_smoke sends it as is)."""
    return {
        "modelId": model,
        "system": [{"text": prompts.text("knowledge/term-meaning/system")}],
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "text": json.dumps(
                            {
                                "language": LANGUAGES[language],
                                "term": term[:200],
                                "definitions": [a[:MOST_CHARS], b[:MOST_CHARS]],
                            },
                            ensure_ascii=False,
                        )
                    }
                ],
            }
        ],
        "inferenceConfig": {"maxTokens": 1024},
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record whether the two definitions mean the same",
                        "inputSchema": {"json": Meaning.model_json_schema()},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
    }


def read(response: dict[str, Any]) -> Meaning:
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    tool = next((b["toolUse"] for b in blocks if b.get("toolUse", {}).get("name") == TOOL), None)
    if tool is None:
        raise InvalidMeaning("The comparison has no verdict")
    try:
        return Meaning.model_validate(tool["input"])
    except ValueError as error:
        raise InvalidMeaning(str(error)) from error


class TermMeanings:
    """Comparisons asked once, kept in the artifact store by their wordings."""

    def __init__(self, artifacts: ArtifactStore, client: Callable[[], Any], model: str):
        self.artifacts, self.client, self.model = artifacts, client, model

    def known(self, project: str, term: str, a: str, b: str, language: str) -> Meaning | None:
        try:
            return Meaning.model_validate_json(
                self.artifacts.get_json(key(project, term, a, b, language))
            )
        except Exception:
            return None

    def compare(
        self, project: str, term: str, a: str, b: str, language: ResponseLanguage
    ) -> Meaning:
        found = self.known(project, term, a, b, language)
        if found is not None:
            return found
        sent = request(self.model, term, a, b, language)
        try:
            meaning = read(self.client().converse(**sent))
        except InvalidMeaning:
            # One retry; an invalid answer is never kept.
            meaning = read(self.client().converse(**sent))
        self.artifacts.put_json(key(project, term, a, b, language), meaning.model_dump_json())
        return meaning
