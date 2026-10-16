"""Durable bundle workflow launch; local development uses the same application stages."""

import json
import threading
from typing import Any

import boto3

RUNS_AS = {"StepFunctionsCollectionStarter": ("api",)}

# The modes of a web source's run of the collection state machine (infra: CollectionMode).
WEB_MODES = {"web_preview", "web_crawl", "web_assemble", "web_summary"}


class StepFunctionsCollectionStarter:
    def __init__(self, arn: str):
        self.arn = arn
        self.client = boto3.client("stepfunctions")

    def start(self, item, mode):
        self.client.start_execution(
            stateMachineArn=self.arn,
            name=f"{item.id}-{mode}-{item.version}",
            input=json.dumps(
                {
                    "project_id": item.project_id,
                    "import_id": item.id,
                    "mode": mode,
                    "token": item.run_token,
                }
            ),
        )

    def start_web(self, source: Any, mode: str) -> None:
        """A web source's step: its preview, or its crawl (rounds, then its import, as
        the collection's own stages)."""
        if mode not in WEB_MODES:
            raise ValueError(f"Not a web source mode: {mode}")
        self.client.start_execution(
            stateMachineArn=self.arn,
            name=f"{source.id}-{mode}-{source.version}",
            input=json.dumps(
                {
                    "project_id": source.project_id,
                    "web_source_id": source.id,
                    "mode": mode,
                    "token": source.run_token,
                }
            ),
        )


class InlineCollectionStarter:
    """Local runs: an import's stages in a thread of this process; its documents wait in
    the in-process analysis queue (InlineDocumentQueue), which finishes the import when
    its last one ends."""

    def __init__(self, collections: Any, web_sources: Any = None) -> None:
        self.collections = collections
        self.web_sources = web_sources
        self.slots = threading.BoundedSemaphore(2)

    def start(self, item, mode):
        event = {"project_id": item.project_id, "import_id": item.id, "token": item.run_token}

        def run():
            with self.slots:
                try:
                    if mode == "prepare":
                        self.collections.prepare(event)
                    elif self.collections.enqueue(event)["finish"]:
                        self.collections.finish(event)
                except Exception as error:
                    self.collections.fail({**event, "error": str(error)})

        threading.Thread(target=run, daemon=True).start()

    def start_web(self, source: Any, mode: str) -> None:
        """Local runs: a web source's steps in a thread, as the state machine runs them."""
        sources = self.web_sources
        event = {
            "project_id": source.project_id,
            "web_source_id": source.id,
            "token": source.run_token,
        }

        def run() -> None:
            with self.slots:
                try:
                    if mode == "web_preview":
                        sources.preview(event)
                        return
                    if mode == "web_summary":
                        while sources.summarize(event)["continue"]:
                            pass
                        return
                    if mode == "web_crawl":
                        while sources.crawl(event)["continue"]:
                            pass
                    done = sources.assemble(event)
                except Exception as error:
                    sources.fail({**event, "error": str(error)})
                    return
                if done["imported"]:
                    imported = {
                        "project_id": source.project_id,
                        "import_id": done["import_id"],
                        "token": done["token"],
                    }
                    try:
                        self.collections.prepare(imported)
                        confirmed = sources.confirm(imported)
                        queued = {**imported, "token": confirmed["token"]}
                        if self.collections.enqueue(queued)["finish"]:
                            self.collections.finish(queued)
                    except Exception as error:
                        sources.fail({**event, "error": str(error)})

        threading.Thread(target=run, daemon=True).start()
