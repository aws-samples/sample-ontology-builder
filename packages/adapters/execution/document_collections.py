"""Durable bundle workflow launch; local development uses the same application stages."""

import json
import threading
from typing import Any

import boto3

RUNS_AS = {"StepFunctionsCollectionStarter": ("api",)}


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


class InlineCollectionStarter:
    """Local runs: an import's stages in a thread of this process; its documents wait in
    the in-process analysis queue (InlineDocumentQueue), which finishes the import when
    its last one ends."""

    def __init__(self, collections: Any) -> None:
        self.collections = collections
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
