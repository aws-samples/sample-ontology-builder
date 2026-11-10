"""Activation history is an immutable remote ref, not a missing local cache."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import membership_activation as activation


def git(root, *args, input=None, check=True):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        input=input,
        text=True,
        capture_output=True,
        check=check,
    )


@pytest.fixture
def repository(tmp_path, monkeypatch):
    # These Git fixtures never inherit a user's credential helpers, URL rewrites,
    # signing or hooks, and the production helper may address only this temp tree.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    origin, work = tmp_path / "origin.git", tmp_path / "working tree"
    origin.mkdir()
    work.mkdir()
    git(origin, "init", "--bare", "-q")
    git(work, "init", "-q")
    git(work, "config", "user.name", "fixture")
    git(work, "config", "user.email", "fixture@example.invalid")
    git(work, "commit", "--allow-empty", "-qm", "reader release")
    git(work, "remote", "add", "origin", str(origin))
    git(work, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
    execute = activation._git

    def only_local_fixture(root, *args):
        assert Path(root).is_relative_to(tmp_path), "never call the real origin in a test"
        return execute(root, *args)

    monkeypatch.setattr(activation, "_git", only_local_fixture)
    return SimpleNamespace(
        work=work,
        origin=origin,
        commit=git(work, "rev-parse", "HEAD").stdout.strip(),
        run=only_local_fixture,
    )


@pytest.mark.parametrize("value", ["true", "false", "yes", "on", " 1", "1 ", "", None, 1, True, []])
def test_nonprotocol_boolean_values_are_unknown(value):
    with pytest.raises(activation.Unknown):
        activation.switch(value)


def test_only_the_two_protocol_values_are_accepted():
    assert activation.switch("0") is False
    assert activation.switch("1") is True


def test_legacy_release_has_no_writer_but_new_reader_must_declare_its_gate():
    assert activation.deployed_writes({}) is False
    for environment in (
        {"KNORIA_MEMBERSHIP_READER_VERSION": "1"},
        {"KNORIA_SPEC_ENGINE": "llm_membership"},
        {activation.WRITE_KEY: None},
        {activation.WRITE_KEY: "0", "KNORIA_SPEC_ENGINE": "llm_membership"},
        {activation.WRITE_KEY: "0", "KNORIA_MEMBERSHIP_READER_VERSION": "2"},
        {activation.WRITE_KEY: "0", "KNORIA_MEMBERSHIP_READER_VERSION": None},
    ):
        with pytest.raises(activation.Unknown):
            activation.deployed_writes(environment)


def test_first_reader_with_writes_off_has_no_activation_history(repository):
    assert activation.read(repository.work) == ""
    assert not activation.activated(
        {activation.WRITE_KEY: "0", "KNORIA_MEMBERSHIP_READER_VERSION": "1"},
        repository.work,
    )
    assert git(
        repository.origin, "show-ref", "--verify", "--quiet", activation.REF, check=False
    ).returncode


def test_enabled_writer_without_an_activation_tag_is_unknown(repository):
    with pytest.raises(activation.Unknown, match="without their activation tag"):
        activation.activated({activation.WRITE_KEY: "1"}, repository.work)


def test_first_activation_is_remote_and_is_never_moved_on_a_later_deploy(repository):
    assert activation.mark(repository.work) == repository.commit
    assert git(repository.origin, "rev-parse", activation.REF).stdout.strip() == repository.commit
    git(repository.work, "commit", "--allow-empty", "-qm", "later release")
    assert activation.mark(repository.work) == repository.commit
    assert git(repository.origin, "rev-parse", activation.REF).stdout.strip() == repository.commit
    assert activation.activated({activation.WRITE_KEY: "0"}, repository.work)


def test_an_uncached_remote_activation_is_verified_without_creating_a_local_tag(
    repository, tmp_path
):
    # This commit exists only through the tag, not through origin/main.
    git(repository.work, "commit", "--allow-empty", "-qm", "first writer release")
    commit = activation.mark(repository.work)
    clone = tmp_path / "new checkout"
    git(tmp_path, "clone", "-q", "--no-local", "--no-tags", str(repository.origin), str(clone))
    assert git(clone, "cat-file", "-e", commit, check=False).returncode
    assert activation._local(clone) == ""
    assert activation.read(clone) == commit
    assert activation._local(clone) == ""
    assert not (clone / ".git/FETCH_HEAD").exists()


def test_a_valid_annotated_activation_tag_is_peeled_to_its_commit(repository):
    git(repository.work, "tag", "-a", activation.TAG, "-m", "first activation")
    git(repository.work, "push", "-q", "origin", activation.REF)
    assert activation.read(repository.work) == repository.commit


def test_changing_annotation_at_the_same_commit_is_still_a_local_remote_mismatch(repository):
    git(repository.work, "tag", "-a", activation.TAG, "-m", "first activation")
    git(repository.work, "push", "-q", "origin", activation.REF)
    git(repository.work, "tag", "-fa", activation.TAG, "-m", "a different annotation")
    with pytest.raises(activation.Unknown, match="disagree"):
        activation.read(repository.work)


@pytest.mark.parametrize("kind", ["blob", "tree"])
def test_a_remote_tag_that_does_not_identify_a_commit_is_unknown(repository, kind):
    if kind == "blob":
        value = git(
            repository.work, "hash-object", "-w", "--stdin", input="not a release"
        ).stdout.strip()
    else:
        value = git(repository.work, "rev-parse", "HEAD^{tree}").stdout.strip()
    git(repository.work, "push", "-q", "origin", f"{value}:{activation.REF}")
    with pytest.raises(activation.Unknown, match="verified commit"):
        activation.read(repository.work)


def test_remote_deletion_does_not_make_an_existing_local_activation_never_happen(repository):
    activation.mark(repository.work)
    git(repository.origin, "update-ref", "-d", activation.REF)
    with pytest.raises(activation.Unknown, match="disagree"):
        activation.read(repository.work)


@pytest.mark.parametrize(
    ("code", "stdout", "stderr"),
    [
        (128, "", "private credentials"),
        (2, "", "private transport error"),
        (0, "", ""),
        (0, "not-an-oid\t" + activation.REF, ""),
        (0, "a" * 40 + "\trefs/tags/unrelated", ""),
        (0, "a" * 40 + "\t" + activation.REF + "^{}", ""),
        (0, ("a" * 40 + "\t" + activation.REF + "\n") * 2, ""),
    ],
)
def test_remote_errors_and_malformed_answers_are_not_absence(
    repository, monkeypatch, code, stdout, stderr, capsys
):
    def broken(root, *args):
        if args[0] == "ls-remote":
            return subprocess.CompletedProcess(args, code, stdout, stderr)
        return repository.run(root, *args)

    monkeypatch.setattr(activation, "_git", broken)
    with pytest.raises(activation.Unknown) as error:
        activation.read(repository.work)
    assert "private" not in str(error.value)
    assert capsys.readouterr().out == ""


def test_a_remote_peeled_oid_must_match_the_actual_commit(repository, monkeypatch):
    def wrong_peel(root, *args):
        if args[0] == "ls-remote":
            output = (
                f"{repository.commit}\t{activation.REF}\n" + "a" * 40 + f"\t{activation.REF}^{{}}\n"
            )
            return subprocess.CompletedProcess(args, 0, output, "")
        return repository.run(root, *args)

    monkeypatch.setattr(activation, "_git", wrong_peel)
    with pytest.raises(activation.Unknown, match="verified commit"):
        activation.read(repository.work)


def test_failed_push_without_a_remote_ref_does_not_create_a_local_activation(
    repository, monkeypatch
):
    def failed(root, *args):
        if args[0] == "push":
            return subprocess.CompletedProcess(args, 1, "", "private rejection")
        return repository.run(root, *args)

    monkeypatch.setattr(activation, "_git", failed)
    with pytest.raises(activation.Unknown, match="not confirmed"):
        activation.mark(repository.work)
    assert activation.read(repository.work) == ""
    assert activation._local(repository.work) == ""


def test_a_concurrent_first_activation_cannot_be_overwritten(repository, monkeypatch):
    git(repository.work, "commit", "--allow-empty", "-qm", "another activation")
    other = git(repository.work, "rev-parse", "HEAD").stdout.strip()
    git(repository.work, "push", "-q", "origin", "HEAD:refs/heads/other")
    git(repository.work, "checkout", "-q", "--detach", repository.commit)

    def another_writer_wins(root, *args):
        if args[0] == "push":
            git(repository.origin, "update-ref", activation.REF, other)
        return repository.run(root, *args)

    monkeypatch.setattr(activation, "_git", another_writer_wins)
    with pytest.raises(activation.Unknown, match="not confirmed"):
        activation.mark(repository.work)
    assert git(repository.origin, "rev-parse", activation.REF).stdout.strip() == other
    assert activation._local(repository.work) == ""


@pytest.mark.parametrize("lost_ack", ["error_status", "exception"])
def test_accepted_push_with_lost_ack_is_reconciled_against_origin(
    repository, monkeypatch, lost_ack
):
    def uncertain(root, *args):
        result = repository.run(root, *args)
        if args[0] == "push":
            assert result.returncode == 0
            if lost_ack == "exception":
                raise activation.Unknown("acknowledgement unavailable")
            return subprocess.CompletedProcess(args, 1, "", "acknowledgement unavailable")
        return result

    monkeypatch.setattr(activation, "_git", uncertain)
    assert activation.mark(repository.work) == repository.commit
    assert activation.read(repository.work) == repository.commit


def test_remote_activation_survives_a_local_cache_write_failure(repository, monkeypatch):
    def cannot_cache(root, *args):
        if args[0] == "update-ref":
            return subprocess.CompletedProcess(args, 1, "", "not writable")
        return repository.run(root, *args)

    monkeypatch.setattr(activation, "_git", cannot_cache)
    with pytest.raises(activation.Unknown, match="local cache"):
        activation.mark(repository.work)
    assert activation.read(repository.work) == repository.commit
    assert activation.activated({activation.WRITE_KEY: "0"}, repository.work)
