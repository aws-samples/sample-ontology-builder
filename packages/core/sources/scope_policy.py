"""The session policy that holds one person's queries to the tables their scope lets them
read, enforced by AWS rather than by our SQL firewall alone: a second wall.

A person with a scope (DataScope.tables) asks through a session assumed with this inline
policy. It only narrows the source role (the session may do what both allow), so it
asks nothing of the customer. It grants Glue reads of the tables readable, S3 reads of
their data where the catalog says it lies, the workgroup's queries, and the query results
folder; a table outside it Athena refuses at Glue or S3, whatever SQL reached it.

What it cannot hold: columns (Athena reads a table's files whole; a denied column stays
the firewall's), and sources Glue and S3 do not guard (a JDBC database, a connector).

Its size: AWS takes at most POLICY_MOST characters of it. Tables are listed one by one,
collapsed to a database's `*` only where every table the last capture found in it is
readable and that capture is fresh (FRESH_FOR), and their data's places to the folder
they share only where no table under it is not readable (Athena reads S3 for a Glue
table alone, so a file under it no table names is read by no query); a policy that
still does not fit is refused, never widened.

The collapse's gap: a table made in the database after the capture is readable under
its `*` until the next capture. There the firewall is the wall: the SQL a question runs
(compiled, or written by a model over the catalog) names the knowledge's tables alone,
and guard_sql refuses any other.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

# The most characters of an inline session policy AWS takes (sts:AssumeRole, Policy).
POLICY_MOST = 2048
# A capture younger than this is taken as Glue's list of a database's tables for a `*`;
# an older one is not, and its tables are named one by one.
FRESH_FOR = timedelta(days=7)
# GetPartition too: Athena reads one partition by its values for a query naming them
# (measured 2026-10-06: a scoped member's partition-equality query was refused without it).
_GLUE_READ = [
    "glue:GetDatabase",
    "glue:GetTable",
    "glue:GetTables",
    "glue:GetPartition",
    "glue:GetPartitions",
]
_ATHENA = [
    "athena:StartQueryExecution",
    "athena:GetQueryExecution",
    "athena:GetQueryResults",
    "athena:StopQueryExecution",
    "athena:GetWorkGroup",
]


class PolicyRefused(Exception):
    """The scope cannot be held by the engine: the person's queries are not run."""

    code = "scope.policy_too_large"

    def __init__(self, code: str, reason: str) -> None:
        self.code = code
        super().__init__(f"[{code}] {reason}")


@dataclass(frozen=True)
class Located:
    """A table the knowledge knows, and where its data lies (Glue's location)."""

    database: str
    name: str
    location: str

    @property
    def id(self) -> str:
        return f"{self.database}.{self.name}"


def _s3(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme not in ("s3", "s3a", "s3n") or not parsed.netloc:
        raise ValueError(url)
    prefix = parsed.path.lstrip("/")
    return parsed.netloc, prefix if not prefix or prefix.endswith("/") else prefix + "/"


def session_policy(
    *,
    account: str,
    region: str,
    workgroup: str,
    output_location: str,
    readable: Iterable[str],
    known: Iterable[Located],
    captured_at: datetime | None = None,
    now: datetime | None = None,
) -> str:
    """The policy, as the characters sent; PolicyRefused when it cannot be written within
    POLICY_MOST, or a readable table's data has no known place."""
    tables = {t.id: t for t in known}
    wanted = sorted(set(readable) & set(tables))
    if not wanted:
        raise PolicyRefused("scope.nothing_readable", "스코프에 이 소스의 테이블이 없습니다.")
    glue = f"arn:aws:glue:{region}:{account}"
    by_database: dict[str, list[str]] = {}
    for table_id in wanted:
        by_database.setdefault(tables[table_id].database, []).append(table_id)
    fresh = captured_at is not None and (now or datetime.now(UTC)) - captured_at < FRESH_FOR
    glue_tables: list[str] = []
    for database, ids in sorted(by_database.items()):
        every = {t.id for t in tables.values() if t.database == database}
        if fresh and every <= set(ids):
            glue_tables.append(f"{glue}:table/{database}/*")  # every table it holds is readable
        else:
            glue_tables += [f"{glue}:table/{database}/{tables[i].name}" for i in ids]
    located: dict[str, tuple[str, str]] = {}
    for table_id in wanted:
        try:
            located[table_id] = _s3(tables[table_id].location)
        except ValueError:
            raise PolicyRefused(
                "scope.location_unknown", f"{table_id}의 데이터 위치를 알 수 없습니다."
            ) from None
    others = []
    for t in tables.values():
        if t.id not in located:
            try:
                others.append(_s3(t.location))
            except ValueError:
                continue
    places = {f"arn:aws:s3:::{b}/{p}*" for b, p in _collapsed(located.values(), others)}
    buckets = {f"arn:aws:s3:::{b}" for b, _ in located.values()}
    out_bucket, out_prefix = _s3(output_location)
    statements = [
        {
            "Effect": "Allow",
            "Action": _GLUE_READ,
            "Resource": [
                f"{glue}:catalog",
                *(f"{glue}:database/{d}" for d in sorted(by_database)),
                *glue_tables,
            ],
        },
        {"Effect": "Allow", "Action": ["s3:GetObject"], "Resource": sorted(places)},
        {
            "Effect": "Allow",
            "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
            "Resource": sorted(buckets | {f"arn:aws:s3:::{out_bucket}"}),
        },
        {
            "Effect": "Allow",
            "Action": ["s3:PutObject", "s3:GetObject", "s3:AbortMultipartUpload"],
            "Resource": [f"arn:aws:s3:::{out_bucket}/{out_prefix}*"],
        },
        {
            "Effect": "Allow",
            "Action": _ATHENA,
            "Resource": [f"arn:aws:athena:{region}:{account}:workgroup/{workgroup}"],
        },
        # Data and results kept under the customer's keys: the role decides which.
        {"Effect": "Allow", "Action": ["kms:Decrypt", "kms:GenerateDataKey"], "Resource": "*"},
    ]
    text = json.dumps({"Version": "2012-10-17", "Statement": statements}, separators=(",", ":"))
    if len(text) > POLICY_MOST:
        raise PolicyRefused(
            PolicyRefused.code,
            f"스코프의 테이블이 많아({len(wanted)}개) 엔진이 지킬 정책({len(text)}자)이 "
            f"{POLICY_MOST}자를 넘습니다. 데이터베이스 단위로 넓히거나 테이블을 줄여 주세요.",
        )
    return text


def _collapsed(
    readable: Iterable[tuple[str, str]], others: list[tuple[str, str]]
) -> set[tuple[str, str]]:
    """The places of the readable tables' data, each bucket's to the folder they share
    when no other table's data lies under it."""
    by_bucket: dict[str, list[str]] = {}
    for bucket, prefix in readable:
        by_bucket.setdefault(bucket, []).append(prefix)
    found: set[tuple[str, str]] = set()
    for bucket, prefixes in by_bucket.items():
        parts = [p.split("/")[:-1] for p in prefixes]
        shared: list[str] = []
        for level in zip(*parts, strict=False):
            if len(set(level)) != 1:
                break
            shared.append(level[0])
        folder = "/".join(shared) + "/" if shared else ""
        clear = all(not (b == bucket and p.startswith(folder)) for b, p in others)
        if folder and clear:
            found.add((bucket, folder))
        else:
            found |= {(bucket, p) for p in prefixes}
    return found


def account_of(role_arn: str) -> str:
    return role_arn.split(":")[4]


def known_tables(catalog_tables: Iterable[Mapping[str, str]]) -> list[Located]:
    """The catalog's tables as the policy reads them."""
    return [Located(t["database"], t["name"], t.get("location", "")) for t in catalog_tables]
