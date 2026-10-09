"""What a source's tables hold in S3, counted, never read: objects and bytes per table and
per partition, how the objects are encrypted (and in whose account a KMS key is), and the
buckets' region. The plan of a one-time copy of a warehouse is sized by it (2026-10-05):
read with the customer's session the analysis already holds, S3 listings and one HEAD a
table; no object's contents, no key's name, only counts, bytes and kinds.

Objects the engine does not read (a job's markers and leftovers: adapters.warehouse.size
._read) are not counted. A part that cannot be listed (no location, the role refusing) is
said, coded, and the rest counted. The records are here; adapters.warehouse.inventory
counts them.
"""

from pydantic import BaseModel

WORKERS = 16


class PartCount(BaseModel):
    values: list[str]
    objects: int = 0
    bytes: int = 0
    unread: str = ""  # coded, when the part could not be listed


class TableInventory(BaseModel):
    table: str
    storage_format: str
    location: str
    partition_keys: list[str]
    partitions: list[PartCount]
    objects: int
    bytes: int
    # How one of its objects is encrypted: "AES256" (SSE-S3), "aws:kms", "aws:kms:dsse",
    # or "" when not said; the KMS key's account alone, never the key's name.
    encryption: str = ""
    kms_key_account: str = ""
    region: str = ""
    unread: list[str] = []
