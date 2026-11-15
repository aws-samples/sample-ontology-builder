"""mise run rollback-to: no rollback while a knowledge candidate waits."""

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.analysis_store import DynamoAnalysisRepository
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from application.analysis.analysis_store import AnalysisRun
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import publish_version
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import rollback_to

TABLE = "knoria-rollback-to"
# Every version's mapping of the first form, which every release reads.
FIRST = lambda *_: 1  # noqa: E731
AT = datetime(2026, 9, 28, tzinfo=UTC)


def test_external_sources_refuse_legacy_rollback_before_any_discard_or_deployment(table, tree):
    import json

    records = boto3.resource("dynamodb").Table(table)
    item = {
        "PK": "PROJECT#source-project",
        "SK": "SOURCE#broken",
        "source": json.dumps(
            {"source_storage": "source-tables-v1", "tables": {"bucket": "missing"}}
        ),
    }
    records.put_item(Item=item)
    with pytest.raises(rollback_to.Refused, match="compatible source reader"):
        rollback_to.rollback(
            "release", tree, table, format_of=FIRST, deploy=lambda _: pytest.fail("must not deploy")
        )
    assert records.get_item(Key={"PK": item["PK"], "SK": item["SK"]})["Item"] == item


def test_rollback_requires_an_eraser_for_graph_heads_and_abandoned_jobs(table, tree):
    records = boto3.resource("dynamodb").Table(table)
    records.put_item(Item={"PK": "PROJECT_GRAPH#project-one#00", "SK": "JOB#source"})
    with pytest.raises(rollback_to.Refused, match="erases graph partitions"):
        rollback_to.rollback(
            "release", tree, table, format_of=FIRST, deploy=lambda _: pytest.fail("must not deploy")
        )


def test_enabled_manifest_writers_refuse_legacy_rollback_even_before_the_first_source(table, tree):
    with pytest.raises(rollback_to.Refused, match="writers are enabled"):
        rollback_to.rollback(
            "release",
            tree,
            table,
            format_of=FIRST,
            source_manifest_writes=True,
            deploy=lambda _: pytest.fail("must not deploy"),
        )


def _question_record(table_name, ident, status, *, role=False, reply=None, body_key=None, **extra):
    import json

    value = {"id": ident, "project_id": "p1", "status": status, **extra}
    if role:
        value["answer"] = {"clarification": {"options": [{"join_path": {"via": ["origin"]}}]}}
    if reply:
        value["term_answer"] = {"question_id": reply, "option": 0}
    item = {
        "PK": "PROJECT#p1",
        "SK": f"QUESTION#{ident}",
        "question": json.dumps({"id": ident, "project_id": "p1", "status": status})
        if body_key
        else json.dumps(value),
    }
    if body_key:
        item["body_key"] = body_key
    boto3.resource("dynamodb").Table(table_name).put_item(Item=item)
    return value


def test_pending_role_choice_blocks_before_any_candidate_is_discarded(table, tree):
    published(table, "p1", candidates=1)
    _question_record(table, "q1", "needs_clarification", role=True)
    with pytest.raises(rollback_to.Refused, match="Complete the choices"):
        rollback_to.rollback(
            "release",
            tree,
            table,
            format_of=FIRST,
            deploy=lambda _: pytest.fail("must not deploy"),
        )
    assert len(rollback_to.waiting(table)) == 1


@pytest.mark.parametrize("cancel_requested", [False, True])
def test_running_role_reply_blocks_even_after_the_original_was_marked_clarified(
    table, tree, cancel_requested
):
    _question_record(table, "q1", "clarified", role=True)
    _question_record(table, "q2", "running", reply="q1", cancel_requested=cancel_requested)
    assert rollback_to.pending_relationship_choices(table, tree) == 1


def test_pending_split_part_keeps_the_role_reply_dependency(table, tree):
    _question_record(table, "q1", "clarified", role=True)
    _question_record(table, "q2", "split", reply="q1")
    _question_record(table, "q3", "running", parent_id="q2")
    assert rollback_to.pending_relationship_choices(table, tree) == 1


def test_complete_role_history_and_unrelated_active_questions_do_not_block(table, tree):
    _question_record(table, "q1", "clarified", role=True)
    _question_record(table, "q2", "answered", reply="q1")
    _question_record(table, "q3", "running")
    assert rollback_to.pending_relationship_choices(table, tree) == 0


def test_external_question_body_is_read_instead_of_the_inline_summary(table, tree):
    import json

    value = _question_record(table, "q1", "needs_clarification", role=True, body_key="body-key")
    reads = []

    def read(key):
        reads.append(key)
        return json.dumps(value)

    assert rollback_to.pending_relationship_choices(table, tree, read) == 1
    assert reads == ["body-key"]


@pytest.mark.parametrize(
    "failure", ["missing", "transport", "malformed", "wrong_identity", "no_reader"]
)
def test_unreadable_external_question_never_passes_the_guard(table, tree, failure):
    import json

    _question_record(table, "q1", "needs_clarification", body_key="body-key")

    def read(_key):
        if failure == "missing":
            raise KeyError("missing body")
        if failure == "transport":
            raise OSError("read failed")
        if failure == "malformed":
            return "{"
        return json.dumps({"id": "other", "project_id": "p1", "status": "answered"})

    with pytest.raises(rollback_to.Refused, match="Cannot verify"):
        rollback_to.pending_relationship_choices(
            table, tree, None if failure == "no_reader" else read
        )


def test_active_reply_with_missing_history_never_passes(table, tree):
    _question_record(table, "q2", "running", reply="missing")
    with pytest.raises(rollback_to.Refused, match="Cannot verify"):
        rollback_to.pending_relationship_choices(table, tree)


def test_unversioned_relationship_source_markers_do_not_advertise_support(tmp_path):
    paths = {
        "packages/core/query/spec.py": "class JoinPathChoice(BaseModel):\n    via: list[str]\n"
        "class Option(BaseModel):\n    join_path: JoinPathChoice\n",
        "packages/core/query/join_choice.py": "def apply(snapshot, spec, choice): pass\n",
        "packages/application/questions/join_selection.py": (
            "from core.query.join_choice import apply\ndef selected_spec(question): pass\n"
        ),
        "packages/application/questions/question_runner.py": (
            "from application.questions.join_selection import selected_spec\n"
            "result = selected_spec(question, turns, snapshot)\n"
        ),
    }
    for name, text in paths.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert not rollback_to.relationship_choice_reader(tmp_path)


@pytest.mark.parametrize("versions", ["(1,)", "(1, 2)", "(2, 1)"])
def test_relationship_reader_uses_declared_versions_independent_of_implementation_names(
    tmp_path, versions
):
    manifest = tmp_path / "packages/application/reader_features.py"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(f"RELATIONSHIP_CHOICE_READER_VERSIONS = {versions}\n")
    (manifest.parent / "renamed_question_service.py").write_text("# implementation may move\n")
    assert rollback_to.relationship_choice_reader(tmp_path)
    assert rollback_to.relationship_choice_reader(Path(__file__).parents[2])


@pytest.mark.parametrize(
    "source",
    [
        "",
        "# RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)\n",
        '"RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)"\n',
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (2,)\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (True,)\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (0, 1)\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (1, 1)\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = [1]\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = int('1')\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)\nRELATIONSHIP_CHOICE_READER_VERSIONS = ()\n",
        "if True:\n    RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)\n",
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (\n",
    ],
)
def test_unrecognized_or_nonliteral_reader_declarations_are_not_compatible(tmp_path, source):
    manifest = tmp_path / "packages/application/reader_features.py"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(source)
    assert not rollback_to.relationship_choice_reader(tmp_path)


def test_reader_manifest_is_never_executed(tmp_path):
    manifest = tmp_path / "packages/application/reader_features.py"
    manifest.parent.mkdir(parents=True)
    marker = tmp_path / "target-code-executed"
    manifest.write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('executed')\n"
        "RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)\n"
    )
    assert not rollback_to.relationship_choice_reader(tmp_path)
    assert not marker.exists()


def test_declared_reader_can_resume_pending_relationship_choices(table, tmp_path):
    manifest = tmp_path / "packages/application/reader_features.py"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)\n")
    _question_record(table, "q1", "needs_clarification", role=True)
    assert rollback_to.pending_relationship_choices(table, tmp_path) == 0


@pytest.mark.parametrize("status", ["answered", "cancelled", "needs_clarification"])
def test_activated_membership_blocks_legacy_target_before_any_discard(table, tree, status):
    published(table, "p1", candidates=1)
    _question_record(
        table,
        "q1",
        status,
        answer={"spec": {"dimensions": [{"membership": {"version": 1}}]}},
    )
    with pytest.raises(rollback_to.Refused, match="Completed answers and saved specs"):
        rollback_to.rollback(
            "release",
            tree,
            table,
            membership_activated=True,
            format_of=FIRST,
            deploy=lambda _: pytest.fail("must not deploy"),
        )
    assert len(rollback_to.waiting(table)) == 1


def test_membership_floor_does_not_depend_on_reading_customer_question_history(
    table, tree, monkeypatch
):
    monkeypatch.setattr(
        rollback_to, "_items", lambda *_: pytest.fail("no history scan is necessary")
    )
    with pytest.raises(rollback_to.Refused, match="rollback floor"):
        rollback_to.rollback("release", tree, table, membership_activated=True, format_of=FIRST)


def test_reader_only_release_can_roll_back_to_a_legacy_reader_before_activation(table, tree):
    seen = []
    assert not rollback_to.membership_reader(tree)
    assert (
        rollback_to.rollback(
            "release",
            tree,
            table,
            membership_activated=False,
            format_of=FIRST,
            deploy=lambda target: seen.append(target) or 0,
        )
        == 0
    )
    assert seen == [tree]


def test_activated_storage_can_roll_back_to_an_earlier_compatible_reader_only_release(table, tree):
    def git(*args):
        return subprocess.run(
            ["git", "-C", str(tree), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    reader = tree / "packages/application/reader_features.py"
    reader.parent.mkdir(parents=True)
    reader.write_text("MEMBERSHIP_READER_VERSIONS = (1,)\n")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "reader with writes off")
    git("tag", "reader-zero")
    compatible = git("rev-parse", "HEAD")
    git(
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "--allow-empty",
        "-qm",
        "first writer deployment",
    )
    activation = git("rev-parse", "HEAD")
    git("tag", "membership-writes-v1")
    git("checkout", "-q", "--detach", "reader-zero")
    seen = []
    assert (
        rollback_to.rollback(
            "reader-zero",
            tree,
            table,
            membership_activated=True,
            running=activation,
            format_of=FIRST,
            deploy=lambda target: seen.append(target) or 0,
        )
        == 0
    )
    assert seen == [tree]
    assert git("rev-parse", "deployed-app") == compatible
    assert git("rev-parse", "membership-writes-v1") == activation


@pytest.mark.parametrize("active", [False, True, None])
def test_rollback_command_uses_authoritative_history_before_any_rollback_work(
    tmp_path, monkeypatch, active
):
    from types import SimpleNamespace

    import deployed_commit
    import knoria_ops
    import membership_activation

    from application import settings as configuration

    raw = {
        "KNORIA_MEMBERSHIP_READER_VERSION": "1",
        "KNORIA_MEMBERSHIP_WRITES": "0",
    }
    seen = []
    monkeypatch.setattr(sys, "argv", ["rollback_to.py", "release", str(tmp_path)])
    monkeypatch.setattr(deployed_commit, "deployed", lambda _: "running-release")
    monkeypatch.setattr(deployed_commit, "deployed_env", lambda: raw)
    monkeypatch.setattr(knoria_ops, "load_deployed_settings", lambda: None)
    monkeypatch.setattr(
        configuration,
        "get_settings",
        lambda: SimpleNamespace(
            table_name="unused",
            artifact_bucket="unused",
            source_manifest_writes=False,
            membership_writes=True,  # a local/cached value cannot replace the live history
        ),
    )
    monkeypatch.setattr(rollback_to, "s3_format", lambda _: FIRST)
    monkeypatch.setattr(rollback_to, "s3_question_body", lambda _: None)

    def history(environment):
        assert environment is raw
        seen.append("history")
        if active is None:
            raise membership_activation.Unknown("membership: remote history unavailable")
        return active

    def execute(*args, **kwargs):
        seen.append(("rollback", kwargs["membership_activated"]))
        return 0

    monkeypatch.setattr(membership_activation, "activated", history)
    monkeypatch.setattr(rollback_to, "rollback", execute)
    assert rollback_to.main() == (1 if active is None else 0)
    assert seen == (["history"] if active is None else ["history", ("rollback", active)])


def test_membership_reader_is_an_explicit_literal_contract(tmp_path):
    manifest = tmp_path / "packages/application/reader_features.py"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("MEMBERSHIP_READER_VERSIONS = (1,)\n")
    assert rollback_to.membership_reader(tmp_path)
    for version in ("(True,)", "(2,)", "[1]", "(1, 1)", "tuple([1])"):
        manifest.write_text(f"MEMBERSHIP_READER_VERSIONS = {version}\n")
        assert not rollback_to.membership_reader(tmp_path)
    assert rollback_to.membership_reader(Path(__file__).parents[2])


def test_reader_promise_from_git_is_read_without_checking_out_or_executing_target(
    tmp_path, monkeypatch
):
    calls = []

    def read(tree, *args):
        calls.append((tree, args))
        return "MEMBERSHIP_READER_VERSIONS = (1,)\n"

    monkeypatch.setattr(rollback_to, "_git", read)
    assert rollback_to.membership_reader(tmp_path, ref="deployed-app")
    assert calls == [(tmp_path, ("show", "deployed-app:packages/application/reader_features.py"))]


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield TABLE


def snapshot(project, version, *terms):
    return KnowledgeSnapshot(
        project_id=project,
        version=version,
        created_at=AT,
        analysis_runs=["run"],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=[
            TermKnowledge(term=t, meaning=t, source="", added_by="", added_at=AT) for t in terms
        ],
    )


def published(table, project, *, candidates):
    knowledge, artifacts = DynamoKnowledgeRepository(table), InMemoryArtifactStore()
    publish_version(
        artifacts, knowledge, snapshot(project, 1), origin="r", applied="a", replaces=None
    )
    for number in range(2, 2 + candidates):
        publish_version(
            artifacts,
            knowledge,
            snapshot(project, number, f"t{number}"),
            origin="run",
            applied="a",
            replaces=1,
            candidate=True,
        )
    return artifacts


def test_rollback_refuses_context_semantics_even_in_a_historical_version(table):
    artifacts = published(table, "p1", candidates=0)
    knowledge = DynamoKnowledgeRepository(table)
    changed = snapshot("p1", 2).model_copy(update={"source_context": {"source": "revision"}})
    publish_version(
        artifacts,
        knowledge,
        changed,
        origin="context",
        applied="approved",
        replaces=1,
        candidate=True,
    )
    assert knowledge.active("p1").version == 1
    assert rollback_to.unreadable_knowledge(table, 1) == [
        "p1 v2 requires knowledge reader schema 2"
    ]
    assert rollback_to.unreadable_knowledge(table, 2) == []


def test_rollback_sees_context_analysis_before_its_run_is_created(table):
    from adapters.persistence.source_context_store import DynamoContextRepository
    from application.projects.source_context_store import ContextDraft

    now = datetime.now(UTC)
    DynamoContextRepository(table).put(
        ContextDraft(
            id="draft",
            project_id="p1",
            created_by="editor",
            created_at=now,
            updated_at=now,
            materials=[],
            phase="analyzing",
            confirmed_revision="revision",
        ),
        None,
    )
    assert rollback_to.unreadable_knowledge(table, 1) == [
        "p1/draft: source context analysis is queued or running"
    ]
    assert rollback_to.unreadable_knowledge(table, 2) == []


@pytest.fixture
def tree(tmp_path):
    """A clean checkout: a repository of its own, one commit."""

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "mise.toml").write_text("")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "release")
    git("tag", "release")
    return tmp_path


def test_every_waiting_candidate_is_discarded_before_the_deploy_runs(table, tree, capsys):
    published(table, "p1", candidates=2)
    published(table, "p2", candidates=1)
    deployed = []

    def deploy(where):
        # By the time the release rolled back to runs, no candidate waits.
        deployed.append((where, rollback_to.waiting(table)))
        return 0

    assert rollback_to.rollback("release", tree, table, deploy=deploy, format_of=FIRST) == 0
    assert deployed == [(tree, [])]
    printed = capsys.readouterr().out
    assert "discarded 3 waiting candidate(s)" in printed
    assert "p1 v2" in printed and "p1 v3" in printed and "p2 v2" in printed
    [version] = [v for v in DynamoKnowledgeRepository(table).list("p1") if v.version == 2]
    assert version.status == "discarded"
    assert (version.decisions[-1].by, version.decisions[-1].reason[:20]) == (
        "rollback",
        "rollback to release:",
    )
    assert DynamoKnowledgeRepository(table).active("p1").version == 1


def test_a_dry_run_lists_and_changes_nothing(table, tree, capsys):
    published(table, "p1", candidates=1)
    assert (
        rollback_to.rollback("release", tree, table, dry_run=True, deploy=None, format_of=FIRST)
        == 0
    )
    assert "would discard 1" in capsys.readouterr().out
    assert [v.version for v in rollback_to.waiting(table)] == [2]


def test_a_tree_not_at_the_ref_or_not_clean_refuses_before_anything_is_discarded(table, tree):
    published(table, "p1", candidates=1)
    (tree / "stray.txt").write_text("x")
    with pytest.raises(rollback_to.Refused, match="untracked"):
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0, format_of=FIRST)
    (tree / "stray.txt").unlink()
    with pytest.raises(rollback_to.Refused, match="not a commit"):
        rollback_to.rollback("no-such-ref", tree, table, deploy=lambda _: 0, format_of=FIRST)
    with pytest.raises(rollback_to.Refused, match="not a checkout"):
        rollback_to.rollback(
            "release", tree / "missing", table, deploy=lambda _: 0, format_of=FIRST
        )
    assert len(rollback_to.waiting(table)) == 1


def test_a_running_candidate_analysis_refuses_the_rollback(table, tree):
    published(table, "p1", candidates=1)
    DynamoAnalysisRepository(table, InMemoryArtifactStore()).put(
        AnalysisRun(
            id="analysis-1",
            project_id="p1",
            source_id="s",
            catalog_key="k",
            status="running",
            stage="interpret",
            budget_bytes=1,
            table_count=1,
            started_at=datetime.now(UTC),  # still within its deadline
            candidate=True,
        )
    )
    with pytest.raises(rollback_to.Refused, match="p1/analysis-1"):
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0, format_of=FIRST)
    assert len(rollback_to.waiting(table)) == 1


def test_a_running_republication_refuses_rollback_until_it_ends_or_expires(table, tree):
    from adapters.persistence.publication_jobs import DynamoPublicationJobs
    from application.analysis.republish import PublicationJob

    published(table, "p1", candidates=1)
    jobs = DynamoPublicationJobs(table)
    job = PublicationJob(
        id="republish-1",
        project_id="p1",
        candidate=2,
        base_version=1,
        source_id="s",
        run_id="analysis-1",
        by="alice",
        created_at=datetime.now(UTC),
    )
    jobs.put(job)
    with pytest.raises(rollback_to.Refused, match="p1/republish-1"):
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0, format_of=FIRST)
    assert len(rollback_to.waiting(table)) == 1
    jobs.put(job.model_copy(update={"created_at": datetime.now(UTC) - timedelta(hours=3)}))
    assert rollback_to.running_candidates(table) == []


def test_the_task_runs_the_rollback_script():
    import tomllib

    tasks = tomllib.loads((Path(__file__).parents[2] / "mise.toml").read_text())["tasks"]
    assert tasks["rollback-to"]["run"] == "uv run python scripts/rollback_to.py"


def test_a_release_that_cannot_read_an_active_mapping_is_refused_before_anything(
    table, tree, capsys
):
    """The tree rolled back to says no forms (a release before they were said): it reads
    the first alone. p1's active version is of the second: its promote is named first."""
    artifacts = published(table, "p1", candidates=1)
    knowledge = DynamoKnowledgeRepository(table)
    later = snapshot("p1", 3, "t3")
    publish_version(artifacts, knowledge, later, origin="r", applied="a", replaces=1)
    published(table, "p2", candidates=0)
    forms = {("p1", 3): 2}

    def format_of(project, version):
        return forms.get((project, version), 1)

    with pytest.raises(rollback_to.Refused) as refused:
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0, format_of=format_of)
    said = str(refused.value)
    assert "p1 v3 (mapping form 2)" in said and "promote p1 1" in said and "p2" not in said
    # Nothing touched: the candidate still waits, v3 is still active.
    assert [v.version for v in rollback_to.waiting(table)] == [2]
    assert knowledge.active("p1").version == 3
    # With no earlier version of a form it reads, it says to republish.
    forms[("p1", 1)] = 2
    with pytest.raises(rollback_to.Refused, match="republish"):
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0, format_of=format_of)


def test_a_release_that_reads_the_active_mappings_form_rolls_back(table, tree):
    rows = tree / "packages/core/knowledge/ontop_rows.py"
    rows.parent.mkdir(parents=True)
    rows.write_text("MAPPING_FORMAT = 2\nREADS_MAPPING_FORMATS = (1, 2)\n")
    subprocess.run(["git", "-C", str(tree), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tree),
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "-qm",
            "r2",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(tree), "tag", "-f", "release"], check=True, capture_output=True
    )
    published(table, "p1", candidates=0)
    assert (
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0, format_of=lambda *_: 2)
        == 0
    )


def test_a_published_version_says_its_mapping_form_and_a_release_before_forms_reads_the_first(
    table, tree
):
    import json

    from mapping_format import readable

    from core.knowledge.ontop_rows import MAPPING_FORMAT

    artifacts = published(table, "p1", candidates=0)
    said = json.loads(artifacts.get_json("projects/p1/knowledge/v0001/mapping-format.json"))
    assert said == {"format": MAPPING_FORMAT}
    assert readable(tree) == (1,)


def test_the_same_knowledge_in_an_older_mapping_form_is_published_again(table):
    """A republish that changed nothing keeps the active version, unless its mapping is
    of an older form (published before forms were said): then the same knowledge is
    published anew, in this release's form."""
    import json

    from core.knowledge.ontop_rows import MAPPING_FORMAT

    artifacts = published(table, "p1", candidates=0)
    knowledge = DynamoKnowledgeRepository(table)
    same = snapshot("p1", 2)
    kept = publish_version(artifacts, knowledge, same, origin="r", applied="a", replaces=1)
    assert kept.version == 1
    # v1 as a release before forms published it: no form beside its mapping.
    artifacts.delete("projects/p1/knowledge/v0001/mapping-format.json")
    first = {
        k: v for k, v in artifacts._items.items() if k.startswith("projects/p1/knowledge/v0001/")
    }
    again = publish_version(artifacts, knowledge, same, origin="r", applied="a", replaces=1)
    # A version is never written again: v1's files are as they were, byte for byte.
    assert {
        k: v for k, v in artifacts._items.items() if k.startswith("projects/p1/knowledge/v0001/")
    } == first
    assert again.version == 2 and knowledge.active("p1").version == 2
    said = json.loads(artifacts.get_json("projects/p1/knowledge/v0002/mapping-format.json"))
    assert said == {"format": MAPPING_FORMAT}


def _tagged(tree):
    return subprocess.run(
        ["git", "-C", str(tree), "rev-parse", "--verify", "--quiet", "deployed-app^{commit}"],
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_the_release_deployed_is_not_rolled_back_to(table, tree):
    head = subprocess.run(
        ["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    with pytest.raises(rollback_to.Refused, match="is the release deployed"):
        rollback_to.rollback(
            "release", tree, table, deploy=lambda _: 0, format_of=FIRST, running=head
        )


@pytest.mark.parametrize("deployed", [0, 1])
def test_deployed_app_moves_to_the_ref_only_once_its_deploy_succeeded(table, tree, deployed):
    other = _commit_beside(tree, "packages/other.py", "the release deployed")
    done = rollback_to.rollback(
        "release", tree, table, deploy=lambda _: deployed, format_of=FIRST, running=other
    )
    assert done == deployed
    assert bool(_tagged(tree)) == (deployed == 0)


def test_a_candidate_analysis_past_its_deadline_does_not_hold_the_rollback(table, tree):
    """It stopped for certain (deadlines.py): read as failed, it publishes nothing later."""
    from application.analysis.deadlines import PIPELINE_DEADLINE

    DynamoAnalysisRepository(table, InMemoryArtifactStore()).put(
        AnalysisRun(
            id="analysis-1",
            project_id="p1",
            source_id="s",
            catalog_key="k",
            status="running",
            stage="interpret",
            budget_bytes=1,
            table_count=1,
            started_at=datetime.now(UTC) - PIPELINE_DEADLINE - timedelta(minutes=1),
            candidate=True,
        )
    )
    assert rollback_to.running_candidates(table) == []


def _commit_beside(tree, path, message):
    """A commit off `release` that adds `path`; the tree is left on `release`, clean."""

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(tree), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    target = tree / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", message)
    sha = git("rev-parse", "HEAD")
    git("checkout", "-q", "--detach", "release")
    return sha


def test_a_target_before_the_mcp_authorization_server_is_refused_once_it_runs(table, tree):
    running = _commit_beside(tree, rollback_to.MCP_AUTHORIZATION_SERVER, "authorization server")
    with pytest.raises(rollback_to.Refused, match="Knoria's own MCP tokens"):
        rollback_to.rollback(
            "release",
            tree,
            table,
            running=running,
            format_of=FIRST,
            deploy=lambda _: pytest.fail("must not deploy"),
        )


def test_the_mcp_floor_lets_an_older_running_release_roll_back(table, tree):
    running = _commit_beside(tree, "packages/other.py", "before the authorization server")
    seen = []
    rollback_to.rollback(
        "release",
        tree,
        table,
        running=running,
        format_of=FIRST,
        deploy=lambda target: seen.append(target) or 0,
    )
    assert seen == [tree]


def test_an_unknown_running_release_cannot_pass_the_mcp_floor(table, tree):
    with pytest.raises(rollback_to.Refused, match="Cannot verify the MCP authorization floor"):
        rollback_to.rollback(
            "release",
            tree,
            table,
            running="0" * 40,
            format_of=FIRST,
            deploy=lambda _: pytest.fail("must not deploy"),
        )
