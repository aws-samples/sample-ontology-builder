from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from application.questions.question_models import claude_only
from core.query.engines import DEFAULT_ENGINE, ENGINES
from core.sources.athena_glue import AthenaGlueConfig

# The models a person may pick for a question beside the default (llm_model_id): the
# deployment lists them (KNORIA_QUESTION_MODELS, from packages/infra main.ts), each granted
# to the answer path. Claude alone (question_models.py).
QUESTION_MODELS = (
    "global.anthropic.claude-sonnet-5-5",
    "global.anthropic.claude-opus-5-5",
    "global.anthropic.claude-haiku-5-5",
)

# The default share of a run's budget its time-semantics measurement may scan.
SEMANTICS_BUDGET_SHARE = 0.5
# Of that, what the time semantics' movement queries may spend; the rest is reserved for
# the measuring stages after them (analysis.py).
MOVEMENT_SHARE = 0.5
# Of what the movements leave, what the scope values leave to the stages read at publish
# (the row identities, then the definition pairs, on the knowledge as published), so the
# stages after them are not starved by the one before.
PUBLISH_SHARE = 0.5
# Of what is left when they are read, what reading the relationships that reach one row may
# spend (a query for each two tables several go between); the definition pairs have the rest.
SAME_ROWS_SHARE = 0.5


# The settings that name a state machine: deployed, each is its name (state_machine_prefix).
STATE_MACHINES = (
    "analysis_state_machine_arn",
    "csv_import_state_machine_arn",
    "file_import_state_machine_arn",
    "source_context_state_machine_arn",
    "document_queue_dispatcher_arn",
    "document_collection_state_machine_arn",
)


class Settings(BaseSettings):
    """Read from KNORIA_* environment variables.

    Authentication defaults to Cognito. The fixed development user is only
    available when KNORIA_AUTH_MODE=dev is set explicitly, so a deployment that
    is missing configuration fails at startup instead of opening up.
    """

    model_config = SettingsConfigDict(env_prefix="KNORIA_")
    # The questions one person may have running at once, across projects (admission):
    # what one person's questions may cost at a time. An operator raises it for an
    # install that asks many at once (a benchmark, a batch).
    max_running_questions: int = Field(default=2, ge=1, le=100)
    # How many parts of a split question are answered at once, each a worker run of its own:
    # the rest wait for one to end. Never under PARTS_AT_ONCE (deadlines.py), which a waiting
    # part's deadline is counted from.
    parts_at_once: int = Field(default=2, ge=2, le=8)
    # Whether the worker answers a split question's first parts in the question's own run
    # instead of starting a run for each (QuestionRunner.parts_here).
    parts_here: bool = False
    knowledge_review_mode: Literal["legacy", "observe", "review"] = "legacy"
    # Empty preserves existing collection analyses. A deliberate generation change
    # re-extracts unchanged files on the next import; it never starts work itself.
    document_reextract_generation: str = ""

    auth_mode: Literal["cognito", "dev"] = "cognito"
    mcp_client_id: str = ""
    mcp_resource_url: str = ""
    mcp_scope: str = ""
    mcp_auth_table_name: str = ""
    mcp_management_function_name: str = ""
    # The secret CloudFront's API origin requests carry, checked by the Lambda entry point
    # (lambda_handler): enforce refuses a request without it, report logs it, off neither.
    origin_digest: str = ""
    origin_check: Literal["off", "report", "enforce"] = "enforce"
    dev_sub: str = "dev-user"
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_client_id: str = ""
    # Empty means in-memory storage, for local development and tests.
    table_name: str = ""
    # Enable only after the compatibility reader has been deployed to every writer/reader.
    source_manifest_writes: bool = False
    # Notifications can be rolled back independently of job/snapshot storage.
    realtime: bool = False
    realtime_url: str = ""
    realtime_table_name: str = ""
    artifact_bucket: str = ""
    # Empty means stages run inline in the API process (local development).
    analysis_state_machine_arn: str = ""
    # The state machines' ARNs' common part (arn:aws:states:<region>:<account>:stateMachine:):
    # a deployed process is given each machine by name, its ARN made here (STATE_MACHINES).
    state_machine_prefix: str = ""
    # A source's analysis scans this much, its profiles counted (about $5 at Athena's price).
    analysis_budget_bytes: int = 1024 * 1024**3
    # The share of a run's budget its metrics' time-semantics measurement may scan, a cap
    # of its own: profiling is counted against the budget, never stopped, so a run's total
    # can go past analysis_budget_bytes by up to this share.
    semantics_budget_share: float = SEMANTICS_BUDGET_SHARE
    # A query written at question time that scans more is stopped while it runs.
    question_scan_limit_bytes: int = 20 * 1024**3
    # A document larger than this is refused when its upload completes.
    document_max_bytes: int = 200 * 1024**2
    llm_model_id: str = "global.anthropic.claude-sonnet-5-5"
    # The models a question may be answered with, comma-separated (model_choices: the
    # default first, then these).
    question_models: Annotated[tuple[str, ...], NoDecode] = QUESTION_MODELS
    # The model a web page's tier is read by when not llm_model_id
    # (docs/engineering/web-sources.md); tiers C and D are read by code.
    # JSON, e.g. {"B": "global.anthropic.claude-haiku-5-5"}.
    document_tier_models: dict[str, str] = {}
    # The model saying what a web page read by code (tiers C and D) is about, in the
    # project's language: its summary (core.documents.about). Empty: its first lines are.
    document_about_model: str = "global.anthropic.claude-haiku-5-5"
    # A web source's requests a second to its site.
    web_source_per_second: float = 3.0
    # Whether a person may stop a question while it is answered (status cancelled). Off
    # until the release before it reads a cancelled question, as split_questions.
    stop_questions: bool = False
    # Opt-in only after paired accuracy/latency/cost evaluation of the same references.
    agent_chat: bool = False
    # Plan at most one request while the agent reads a new conversation. A rewritten
    # question or an opening without an ask can cost one unused planning request.
    plan_ahead: bool = True
    # Saved answer prose is sent to the configured model only when explicitly enabled.
    answer_translation: bool = False
    # Document/website knowledge can answer without SQL tables. Projects with only
    # databases keep the existing agent rollout switch.
    document_chat: bool = True
    # Who writes the QuerySpec from a question (core.query.engines).
    spec_engine: str = DEFAULT_ENGINE
    # Reader-only releases keep this false. Enable only after all live readers are
    # compatible and the first activation is durably tagged by the release gate.
    membership_writes: bool = False
    # Whether a question asking independent computations is answered as its parts
    # (status split). Off until the release before it reads a split question: a
    # rollback to one that cannot would find questions it cannot read.
    split_questions: bool = False
    # Whether a question past the linking target searches the knowledge index for its
    # items (application/knowledge/knowledge_search.py) beside its approved names.
    knowledge_search: bool = False
    # Which questions are sent a selection of the knowledge: every one ("all"), or only
    # those whose whole catalog is past the target ("large", the earlier behavior). A
    # project of any size is sent the knowledge its question needs, not all of it.
    knowledge_selection: Literal["large", "all"] = "all"
    # How a question past the target is linked: "wide", BM25's tables beside the model's
    # pick, every column of each; "lean", the pick and the seeds' tables whole and the
    # tables joined through by their keys (core.query.linking.link lean, measured on the
    # right answers' knowledge before it is the default).
    knowledge_linking: Literal["wide", "lean"] = "wide"
    # Whether the model writing the SQL itself may look at the data first, a few read-only
    # queries within the question's scan (core.query.explore). Off until it is measured to
    # answer what is not answered today and to lose nothing that is.
    explore_sql: bool = False
    # Whether the model writing the SQL itself is told what the analysis found of each table,
    # column and metric (what a row is, a column's unit, how it is written: core.query.
    # findings), which its catalog names only. One that may look at the data always is.
    sql_findings: bool = False
    # Whether a question naming a document is read with every rule the document states, as
    # what its name means (core.documents.rule_sets). Off until it is measured to answer what
    # is asked back today and to lose nothing that is answered.
    named_rules: bool = False
    document_calculations: bool = True
    # Whether a column holding another table's keys under words no rule ties to it is read by
    # a model for what it refers to, as an analysis is published (core.knowledge
    # .reference_readings). Off: it waits for a person, as a pair to confirm.
    read_references: bool = True
    # Whether what each rule of a document bears on is read as it is published, for a
    # question to be given a figure's rules with it (core.documents.bearings).
    document_bearings: bool = True
    # Whether a question back the QuerySpec's writer asks is read once more by it before the
    # person is asked: what is settled left out, what else is open put in, or the answer
    # written in its place (core.query.second_look).
    second_look: bool = True
    # Whether the later paths are asked for less: not for a form they have no value of, all
    # of them once more only where one lacked a table, SQL that did not run written again
    # in its own place (core.query.lean), a query's writer told to call its tool and not
    # held to its schema (core.query.chosen_call). Off until it is measured to lose no answer.
    lean_paths: bool = False
    # The commit this build was deployed from (deploy-app sets KNORIA_COMMIT); "": a build
    # deployed without one, or not deployed. Said in an evaluation, to compare runs of one
    # build.
    commit: str = ""
    # Projects left deleting erased again on the worker's schedule (project_deletion.
    # redrive): on by default, an owner's deletion finished even if its first run stopped;
    # dry_run says what it would erase, erasing nothing; off, nothing.
    erase_redrive: Literal["off", "dry_run", "on"] = "on"
    # Uploaded CSV files and the Parquet tables made from them (our own account).
    datalake_bucket: str = ""
    csv_workgroup: str = "knoria"
    csv_query_output: str = ""
    # The role a scoped member's CSV questions are read as, held to their tables by a
    # session policy; empty: CSV scopes are the firewall's alone (locally).
    csv_scoped_reader_role_arn: str = ""
    # Warehouses copied once into our account (a warehouse_copy source): their bucket,
    # their workgroup, and the role a scoped member's questions of them are read as.
    copies_bucket: str = ""
    copy_workgroup: str = "knoria-copy"
    copy_scoped_reader_role_arn: str = ""
    # Operator grants for existing catalogs in the deployment account, by project.
    # Each entry fixes its region, catalog, databases, workgroup and result location.
    # Owned warehouse copies are granted automatically, without configuration.
    current_account_connections: dict[str, list[AthenaGlueConfig]] = {}
    # Deployment-owned immutable S3 asset: s3://bucket/key#<sha256 of exact JSON bytes>.
    # When set, it replaces inline grants; an unreadable reference must fail closed.
    current_account_connections_ref: str = ""
    current_account_scoped_reader_role_arn: str = ""
    # The install's worker role, which a customer's role trusts beside the project's External
    # ID (the stack sets it on the API); empty: not deployed, so none to name.
    worker_role_arn: str = ""
    # A scoped member's queries held by the engine too (scope_policy); off: the firewall's
    # alone (to turn it off should the engine be found not to hold a scope).
    scope_engine: bool = True
    csv_import_state_machine_arn: str = ""
    file_import_state_machine_arn: str = ""
    csv_max_file_bytes: int = 1024**3
    # Enable after every deployed reader understands file_upload. Local dev is enabled
    # by the API assembly so the feature can be exercised without a rollout.
    file_uploads: bool = False
    # Writers opt in after all readers can load source-context revisions (schema 2).
    # Turning this off stops new drafts; already published semantics are still read.
    source_context: bool = False
    source_context_state_machine_arn: str = ""
    # Empty means questions are answered inline in the API process (local development).
    question_function_name: str = ""
    # Registered evaluations have a separate concurrency pool from interactive questions.
    evaluation_function_name: str = ""
    # Prepares an uploaded JSON file, on a concurrency of its own; empty means in this
    # process (local development), unless a source worker is configured: then none.
    json_function_name: str = ""
    # The Ontop translator, when the Ontop comparison is deployed.
    ontop_function_name: str = ""
    # What one Ontop translation may take (seconds), and whether a turn whose translation
    # failed on Ontop's side asks it nothing more (application/questions/ontop_guard.py).
    ontop_timeout_s: int = 25
    ontop_skip_after_error: bool = True
    # Loads a published version into the graph; empty when there is no graph (locally).
    graph_loader_function_name: str = ""
    # Reads what the documents say about an answer from the graph; empty: answers go without.
    graph_reader_function_name: str = ""
    # Uploaded documents and everything made from them; empty means in memory.
    document_bucket: str = ""
    # Finds the lines on scanned pages; empty means a scan's evidence has no page boxes.
    ocr_function_name: str = ""
    document_renderer_function_name: str = ""
    document_renderer_image: str = "knoria-document-renderer:local"
    document_embedding_model: str = "amazon.nova-2-multimodal-embeddings-v1:0"
    document_embedding_region: str = "us-east-1"
    # The search collection's endpoint (Knoria-Data's SearchCollection, OpenSearch
    # Serverless): documents' and knowledge's search records; empty means in memory (local
    # development).
    search_endpoint: str = ""
    # Which search index this install was made with: "s3vectors" (an S3 vector bucket,
    # KNORIA_SEARCH_VECTOR_BUCKET), "lancedb" (the search service Lambda,
    # KNORIA_SEARCH_FUNCTION_NAME) or "opensearch" (KNORIA_SEARCH_ENDPOINT); "" with an
    # endpoint is an install made before the choice (OpenSearch).
    search_backend: Literal["", "s3vectors", "lancedb", "opensearch"] = ""
    search_function_name: str = ""
    search_vector_bucket: str = ""
    # The analysis queue (SQS FIFO) and the state machine that takes its turns
    # (adapters.execution.document_queue); empty means documents are analyzed in the API
    # process, one at a time all the same (local development).
    document_queue_url: str = ""
    document_queue_dispatcher_arn: str = ""
    # Documents analyzed at once (the queue's lanes); their pages share the stage's model
    # calls (document_queue.MODEL_CALLS_AT_ONCE).
    document_lanes: int = 1
    document_collection_state_machine_arn: str = ""
    # The worker that reaches customer sources through their roles; the API holds no such
    # access itself. Empty means this process reaches them (local development and tests).
    source_function_name: str = ""
    # Customer roles admitted although their trust does not check the External ID
    # (connected before the check existed), each for the one project it serves:
    # `role-arn=project-id`, comma-separated.
    trusted_roles: Annotated[dict[str, str], NoDecode] = {}

    @field_validator("trusted_roles", mode="before")
    @classmethod
    def _role_and_project(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        roles = {}
        for pair in (p.strip() for p in value.split(",") if p.strip()):
            role, _, project = pair.rpartition("=")
            if not role or not project.strip():
                raise ValueError(f"신뢰 역할은 역할=프로젝트로 적습니다: {pair}")
            roles[role.strip()] = project.strip()
        return roles

    @field_validator("question_models", mode="before")
    @classmethod
    def _model_list(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(m.strip() for m in value.split(",") if m.strip())
        return value

    @model_validator(mode="before")
    @classmethod
    def _state_machines(cls, data: Any) -> Any:
        """A state machine named without its ARN's common part gets it (state_machine_prefix)."""
        if not isinstance(data, dict):
            return data
        prefix = data.get("state_machine_prefix") or ""
        if not prefix:
            return data
        made = dict(data)
        for name in STATE_MACHINES:
            value = made.get(name)
            if isinstance(value, str) and value and not value.startswith("arn:"):
                made[name] = prefix + value
        return made

    @model_validator(mode="after")
    def _claude_models(self) -> Settings:
        claude_only(self.model_choices)
        claude_only(tuple(self.document_tier_models.values()))
        claude_only((self.document_about_model,) if self.document_about_model else ())
        return self

    @property
    def model_choices(self) -> tuple[str, ...]:
        """The models a question may be answered with: the default first."""
        return (self.llm_model_id, *(m for m in self.question_models if m != self.llm_model_id))

    @field_validator("spec_engine")
    @classmethod
    def _known_engine(cls, value: str) -> str:
        if value not in ENGINES:
            raise ValueError(f"unknown spec engine {value!r}; known: {', '.join(sorted(ENGINES))}")
        return value

    @field_validator("membership_writes", mode="before")
    @classmethod
    def _membership_switch(cls, value: object) -> bool:
        if type(value) is bool:
            return value
        if type(value) is int and value in (0, 1):
            return bool(value)
        if value in ("0", "1"):
            return value == "1"
        raise ValueError("KNORIA_MEMBERSHIP_WRITES must be exactly 0 or 1")

    @model_validator(mode="after")
    def _membership_writer_is_enabled(self) -> Settings:
        if self.spec_engine == "llm_membership" and not self.membership_writes:
            raise ValueError("llm_membership requires KNORIA_MEMBERSHIP_WRITES=1")
        return self

    @model_validator(mode="after")
    def _cognito_is_configured(self) -> Settings:
        missing = [
            name
            for name in ("cognito_region", "cognito_user_pool_id", "cognito_client_id")
            if self.auth_mode == "cognito" and not getattr(self, name)
        ]
        if missing:
            raise ValueError(f"Cognito auth requires {', '.join(missing)}")
        return self

    @property
    def cognito_issuer(self) -> str:
        return (
            f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


class ReservedAppNames(BaseSettings):
    """The brands an MCP client registering itself may not name its app by: a security
    deny-list (no client passes for a pre-registered one), the deployment's to set
    (KNORIA_MCP_RESERVED_APP_NAMES, _WORDS: comma-separated). Matched as their confusable
    skeletons (knoria_mcp.oauth_names): `names` anywhere in an app's name, `words` as the
    whole of it. Apart from Settings: an app's name is checked where no other setting is
    read (a client's registration, its tests)."""

    model_config = SettingsConfigDict(env_prefix="KNORIA_MCP_RESERVED_APP_")
    names: Annotated[tuple[str, ...], NoDecode] = (
        "Knoria",
        "Amazon Quick",
        "크노리아",
        "노리아",
        "아마존 퀵",
        "クノリア",
        "ノリア",
        "アマゾンクイック",
    )
    words: Annotated[tuple[str, ...], NoDecode] = ("Quick", "퀵", "クイック")

    @field_validator("names", "words", mode="before")
    @classmethod
    def _listed(cls, value: Any) -> Any:
        if isinstance(value, str):
            return tuple(name.strip() for name in value.split(",") if name.strip())
        return value


@lru_cache
def reserved_app_names() -> ReservedAppNames:
    return ReservedAppNames()
