"""Publication jobs live beside analyses, outside knowledge versions and observations."""

import boto3
from boto3.dynamodb.conditions import Key

from application.analysis.republish import PublicationJob, job_prefix

RUNS_AS = {"DynamoPublicationJobs": ("api", "worker")}


class DynamoPublicationJobs:
    def __init__(self, table_name: str) -> None:
        self.table = boto3.resource("dynamodb").Table(table_name)

    def put(self, job: PublicationJob) -> None:
        self.table.put_item(
            Item={
                "PK": f"PROJECT#{job.project_id}",
                "SK": f"PUBLICATION#{job.id}",
                "job": job.model_dump_json(),
            }
        )

    def get(self, project: str, id: str) -> PublicationJob | None:
        item = self.table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": f"PUBLICATION#{id}"},
            ConsistentRead=True,
        ).get("Item")
        return PublicationJob.model_validate_json(item["job"]) if item else None

    def latest(self, project: str, candidate: int) -> PublicationJob | None:
        items = self.table.query(
            KeyConditionExpression=Key("PK").eq(f"PROJECT#{project}")
            & Key("SK").begins_with(f"PUBLICATION#{job_prefix(candidate)}"),
            ScanIndexForward=False,
            Limit=1,
            ConsistentRead=True,
        ).get("Items", [])
        return PublicationJob.model_validate_json(items[0]["job"]) if items else None
