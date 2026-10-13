"""Durable bundle workflow launch; local development uses the same application stages."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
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
    def __init__(self, collections: Any, pipeline: Any) -> None:
        self.collections, self.pipeline = collections, pipeline
        self.slots = threading.BoundedSemaphore(2)

    def start(self, item, mode):
        event = {"project_id": item.project_id, "import_id": item.id, "token": item.run_token}

        def run():
            with self.slots:
                try:
                    if mode == "prepare":
                        self.collections.prepare(event)
                        return
                    while True:
                        batch = self.collections.batch(event)
                        if batch["done"]:
                            break

                        def one(id):
                            started = self.collections.start_document({**event, "document_id": id})
                            try:
                                if not started["skip"]:
                                    self.pipeline.run(
                                        self.collections.documents.get(item.project_id, id)
                                    )
                            finally:
                                self.collections.record_document(
                                    {**event, "document_id": id, "attempt": item.attempt}
                                )

                        with ThreadPoolExecutor(max_workers=2) as pool:
                            futures = [pool.submit(one, id) for id in batch["documents"]]
                            for future in futures:
                                with suppress(Exception):  # The document records its failure.
                                    future.result()
                        self.collections.record_batch(batch)
                    self.collections.finish(event)
                except Exception as error:
                    self.collections.fail({**event, "error": str(error)})

        threading.Thread(target=run, daemon=True).start()
