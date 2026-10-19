"""The mutation gate, a ratchet (scripts/mutation_gate.py): a changed plan module that
falls below its baseline fails it, the score is read from files, and an equivalent
entry that names no mutant any more fails it too."""

import configparser
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
import mutation_gate as gate
from mutation_gate import (
    PLAN,
    Mutant,
    changed_modules,
    equivalents_of,
    function_of,
    git_changed,
    group_of,
    module_of,
    raised,
    read_equivalents,
    tally,
    verdict,
)

PERIODS = "core.query.plan.periods"


def mutant(name, status="survived", before="x = 1", after="x = 2", context=()):
    diff = (*((" ", c) for c in context), ("-", f"    {before}"), ("+", f"    {after}"))
    return Mutant(name, status, diff)


def test_a_mutant_is_named_by_its_module_and_function():
    assert module_of(f"{PERIODS}.x_estimate__mutmut_3") == "periods"
    assert module_of("core.query.plan.x_compile_plan__mutmut_1") == "__init__"
    assert function_of(f"{PERIODS}.x__grain__mutmut_2") == "_grain"
    assert function_of("core.query.plan.nodes.xǁTrimǁ__post_init____mutmut_1") == (
        "Trim.__post_init__"
    )


def test_a_named_module_reconnects_existing_tests_after_extracting_a_helper(tmp_path, monkeypatch):
    mutants = tmp_path / "mutants"
    mutants.mkdir()
    stats = mutants / "mutmut-stats.json"
    stats.write_text('{"old_function": ["existing_test"]}')
    verdict = mutants / "combined.py.meta"
    verdict.write_text("existing verdicts")
    monkeypatch.setattr(gate, "MUTMUT", tmp_path)

    def collect_then_run(command, *, cwd):
        assert cwd == tmp_path
        assert command[-1] == "core.query.plan.combined.*"
        # Without a cached call graph the runner collects every selected test,
        # including unchanged tests that now call the extracted helper.
        assert not stats.exists()
        stats.write_text('{"new_helper": ["existing_test", "new_test"]}')
        assert verdict.read_text() == "existing verdicts"
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(gate.subprocess, "run", collect_then_run)
    assert gate._run(["combined"]) == 0
    assert json.loads(stats.read_text())["new_helper"] == ["existing_test", "new_test"]


def test_the_modules_changed_are_the_plan_s_own_files():
    paths = [
        f"{PLAN}/periods.py",
        f"{PLAN}/__init__.py",
        f"{PLAN}/README.md",
        "packages/core/query/answer.py",
    ]
    assert changed_modules(paths) == {"periods", "__init__"}


def test_a_plan_file_changed_from_main_is_found_committed_or_not(tmp_path):
    def git(*args):
        who = ["-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(["git", *who, *args], cwd=tmp_path, check=True, capture_output=True)

    plan = tmp_path / PLAN
    plan.mkdir(parents=True)
    for name in ("periods.py", "lower.py", "render.py"):
        (plan / name).write_text("x = 1\n")
    git("init", "-b", "main")
    git("add", ".")
    git("commit", "-m", "base")
    git("checkout", "-b", "work")
    (plan / "periods.py").write_text("x = 2\n")
    git("commit", "-am", "periods")
    (plan / "lower.py").write_text("x = 3\n")  # not committed
    (plan / "shadow.py").write_text("x = 4\n")  # new, untracked
    # What main took after this branch left it is not this branch's change.
    git("checkout", "main")
    (plan / "render.py").write_text("x = 5\n")
    git("commit", "-m", "render on main", "--", str(plan / "render.py"))
    git("checkout", "work")
    assert changed_modules(git_changed(tmp_path)) == {"periods", "lower", "shadow"}


def test_an_equivalent_names_a_surviving_mutant_and_goes_stale_loudly():
    entries = read_equivalents(
        "# comment\n"
        'B\tperiods\t_grain\treturn "day"\treturn "DAY"\tcase\n'
        'C\tperiods\t_grain\tq = names("t")\tq = names("T")\tprefix\n'
        "C\tperiods\t_grain\tgone = 1\tgone = 2\tthe line changed\n"
        "B\tlower\t_x\ta\tb\tnot run\n"
    )
    mutants = [
        mutant(f"{PERIODS}.x__grain__mutmut_1", before='return "day"', after='return "DAY"'),
        mutant(
            f"{PERIODS}.x__grain__mutmut_2",
            "killed",
            before='q = names("t")',
            after='q = names("T")',
        ),
    ]
    named, stale = equivalents_of(mutants, entries, {"periods"})
    assert named == {f"{PERIODS}.x__grain__mutmut_1"}
    assert [s.split("(")[-1] for s in stale] == [
        "its mutant is killed now)",
        "no mutant of that line and mutation)",
    ]
    with pytest.raises(ValueError, match="6 cells"):
        read_equivalents("B\tperiods\tonly three\n")


def test_a_module_below_its_baseline_fails_and_a_new_one_holds_the_target():
    mutants = [
        mutant(f"{PERIODS}.x_a__mutmut_1", "killed"),
        mutant(f"{PERIODS}.x_a__mutmut_2", "no tests"),
        mutant(f"{PERIODS}.x_a__mutmut_3", "timeout"),
        mutant(f"{PERIODS}.x_a__mutmut_4", "skipped"),
        mutant(f"{PERIODS}.x_a__mutmut_5", "survived"),
        mutant("core.query.plan.shadow.x_b__mutmut_1", "killed"),
        mutant("core.query.plan.shadow.x_b__mutmut_2", "survived"),
    ]
    scores = tally(mutants, {f"{PERIODS}.x_a__mutmut_5"})
    # Killed and timed out, of those counted: the equivalent and the skipped are not.
    assert (scores["periods"].killed, scores["periods"].lived, scores["periods"].equivalent) == (
        2,
        1,
        1,
    )
    assert round(scores["periods"].score, 2) == 66.67
    assert verdict(scores, {"periods": {"score": 66.67}, "shadow": {"score": 40.0}}) == []
    assert verdict(scores, {"periods": {"score": 70.0}}) == [
        "periods: 66.67% is below its baseline 70.00%",
        "shadow: 50.00% is below its baseline 90.00%",
    ]


def test_a_baseline_is_raised_where_a_module_rose_and_never_lowered():
    scores = tally(
        [mutant(f"{PERIODS}.x_a__mutmut_1", "killed"), mutant(f"{PERIODS}.x_a__mutmut_2")], set()
    )
    new, _ = raised({"periods": {"score": 40.0}, "lower": {"score": 80.0}}, scores)
    assert new["periods"]["score"] == 50.0 and new["lower"] == {"score": 80.0}
    new, said = raised({"periods": {"score": 60.0}}, scores)
    assert new["periods"] == {"score": 60.0} and "not lowered" in said[0]


def test_mutants_are_grouped_correctness_before_text():
    join = "core.query.plan.nodes.xǁJoinN1ǁ__post_init____mutmut_15"
    assert group_of(mutant(join, before='if c not in ("N:1", "1:1"):')) == "joins"
    resolve = "core.query.plan.resolve.x__measure__mutmut_9"
    opened = ("raise ResolveError(", '"measure.by",')
    assert group_of(mutant(resolve, before="measure=m.label,", context=opened)) == "refusals"
    closed = ("raise ResolveError(", '"measure.by",', ")")
    assert group_of(mutant(resolve, before="measure=m.label,", context=closed)) is None
    render = "core.query.plan.render.x__later__mutmut_2"
    assert group_of(mutant(render, before='return note("later.span", n=1)')) == "notes"
    assert group_of(mutant("core.query.plan.render.x_describe__mutmut_4")) == "explain"


def test_the_gate_fails_when_a_changed_module_falls_below_its_baseline(
    tmp_path, monkeypatch, capsys
):
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"target": 90, "modules": {"periods": {"score": 75.0}}}))
    equivalents = tmp_path / "equivalents.tsv"
    equivalents.write_text("")
    (tmp_path / "mutants").mkdir()
    monkeypatch.setattr(gate, "BASELINE", baseline)
    monkeypatch.setattr(gate, "EQUIVALENTS", equivalents)
    monkeypatch.setattr(gate, "MUTMUT", tmp_path)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "git_changed", lambda: [f"{PLAN}/periods.py"])
    ran: list = []
    monkeypatch.setattr(gate, "_run", lambda modules: ran.append(modules) or 0)
    fell = [mutant(f"{PERIODS}.x_a__mutmut_1", "killed"), mutant(f"{PERIODS}.x_a__mutmut_2")]
    monkeypatch.setattr(gate, "_mutants", lambda modules: fell)
    assert gate.main([]) == 1
    assert ran == [["periods"]]
    assert "periods: 50.00% is below its baseline 75.00%" in capsys.readouterr().out
    # A run cut short (mutants not checked) is no verdict.
    cut = [*fell, mutant(f"{PERIODS}.x_a__mutmut_3", "not checked")]
    monkeypatch.setattr(gate, "_mutants", lambda modules: cut)
    assert gate.main([]) == 2
    monkeypatch.setattr(gate, "_run", lambda modules: 1)
    assert gate.main([]) == 2
    monkeypatch.setattr(gate, "_run", lambda modules: 0)
    held = [*(mutant(f"{PERIODS}.x_a__mutmut_{i}", "killed") for i in range(3)), fell[1]]
    monkeypatch.setattr(gate, "_mutants", lambda modules: held)
    assert gate.main([]) == 0
    # Raising it is its own step, written to the file.
    assert gate.main(["--raise-baseline", "--report"]) == 0
    assert json.loads(baseline.read_text())["modules"]["periods"]["score"] == 75.0
    monkeypatch.setattr(gate, "git_changed", lambda: [])
    assert gate.main([]) == 0
    # A module named is run, changed or not.
    ran.clear()
    monkeypatch.setattr(gate, "_run", lambda modules: ran.append(modules) or 0)
    assert gate.main(["--modules", "periods"]) == 0 and ran == [["periods"]]


def test_every_test_importing_the_plan_is_one_a_mutant_runs_and_no_other():
    """A test of the plan left out of [mutmut] would kill nothing, silently (three were,
    each found late): the list written is the one derived from the imports, as mutmut reads
    it (setup.cfg's list: a line each)."""
    config = configparser.ConfigParser()
    config.read(Path(__file__).parents[2] / "setup.cfg")
    listed = config.get("mutmut", "pytest_add_cli_args_test_selection")
    assert [line for line in listed.split("\n") if line] == gate.selection()


def test_a_new_test_importing_the_plan_is_selected_by_its_import_whatever_its_name(tmp_path):
    tests = tmp_path / "packages/core/tests"
    (tests / "oracle").mkdir(parents=True)
    for name, text in {
        "test_new.py": "from core.query.plan import compile_plan\n",
        "test_nodes.py": "from core.query.plan.nodes import Scan\n",
        "test_by_name.py": "from core.query import (\n    notes,\n    plan,\n)\n",
        "test_other.py": "from core.query.direct import catalog\n",
        "test_plan_types.py": "from core.query.plan import compile_plan\n",
        "test_trino_conformance.py": "from core.query.plan import compile_plan\n",
        "oracle/test_survey.py": "from core.query.plan import compile_plan\n",
    }.items():
        (tests / name).write_text(text)
    assert gate.selection(tmp_path) == [
        "core/tests/test_by_name.py",
        "core/tests/test_new.py",
        "core/tests/test_nodes.py",
    ]


def test_the_selection_is_written_in_place_and_checked_against_the_derived_one(
    tmp_path, monkeypatch, capsys
):
    text = (Path(__file__).parents[2] / "setup.cfg").read_text()
    written = gate.with_selection(text, ["core/tests/test_a.py", "core/tests/test_b.py"])
    assert gate.written_selection(written) == ["core/tests/test_a.py", "core/tests/test_b.py"]
    kept = written.partition("\npytest_add_cli_args_test_selection =")[0]
    assert kept == text.partition("\npytest_add_cli_args_test_selection =")[0]  # the rest kept
    config = tmp_path / "setup.cfg"
    config.write_text(written)
    monkeypatch.setattr(gate, "CONFIG", config)
    monkeypatch.setattr(gate, "selection", lambda: ["core/tests/test_a.py", "core/tests/test_c.py"])
    assert gate.main(["--check-selection"]) == 1
    said = capsys.readouterr().out
    assert "core/tests/test_c.py imports the plan" in said
    assert "core/tests/test_b.py is in" in said
    assert gate.main(["--write-selection"]) == 0
    assert gate.main(["--check-selection"]) == 0


def _tests(core, **files):
    for name, text in files.items():
        path = core / "tests" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def test_a_function_s_digest_moves_with_each_test_that_reaches_it(tmp_path):
    """A function's verdicts were judged by the tests reaching it (mutmut's stats): each
    test's own source, and what its file's tests share (the file's other code, the
    conftest.py above it, the test modules it imports). A test changed moves only the
    functions it reaches."""
    _tests(
        tmp_path,
        **{
            "conftest.py": "",
            "helper.py": "X = 1\n",
            "test_a.py": "from helper import X\n\n\ndef test_one():\n    assert X\n\n\n"
            "def test_two():\n    assert X\n",
            "test_b.py": "def test_x():\n    pass\n",
            "test_c.py": "from test_a import X\n\n\ndef test_z():\n    assert X\n",
        },
    )
    one, two, x, z = (f"{PERIODS}.x_{n}" for n in ("one", "two", "x", "z"))
    stats = {
        "tests_by_mangled_function_name": {
            one: ["tests/test_a.py::test_one"],
            two: ["tests/test_a.py::test_two[case]"],
            x: ["tests/test_b.py::test_x"],
            z: ["tests/test_c.py::test_z"],
        }
    }
    first = gate.digests(tmp_path, stats)
    text = (tmp_path / "tests" / "test_a.py").read_text()
    _tests(
        tmp_path,
        **{"test_a.py": text.replace("def test_one():\n    assert X", "def test_one():\n    pass")},
    )
    # (test_c imports test_a for what its tests share, not for its tests)
    assert gate.tests_changed(first, gate.digests(tmp_path, stats)) == {one}
    _tests(tmp_path, **{"test_a.py": text, "helper.py": "X = 2\n"})
    assert gate.tests_changed(first, gate.digests(tmp_path, stats)) == {one, two, z}
    _tests(tmp_path, **{"helper.py": "X = 1\n", "test_a.py": "Y = 0\n" + text})
    assert gate.tests_changed(first, gate.digests(tmp_path, stats)) == {one, two, z}
    _tests(tmp_path, **{"test_a.py": text, "conftest.py": "import pytest\n"})
    assert gate.tests_changed(first, gate.digests(tmp_path, stats)) == {one, two, x, z}
    _tests(tmp_path, **{"conftest.py": ""})
    assert gate.tests_changed(first, gate.digests(tmp_path, stats)) == set()
    (tmp_path / "tests" / "test_b.py").unlink()  # a test deleted: judged again
    assert gate.tests_changed(first, gate.digests(tmp_path, stats)) == {x}
    # A function with no digest kept is as mutmut keeps it.
    assert gate.tests_changed({}, first) == set()
    assert gate.function_of_key(f"{PERIODS}.x_a__mutmut_3") == f"{PERIODS}.x_a"
    assert gate.function_of_key("core.query.plan.__init__.x_c__mutmut_1") == ("core.query.plan.x_c")


def test_every_digest_moves_with_a_conftest_above_the_tests_up_to_the_repository_s_root(
    tmp_path, monkeypatch
):
    """pytest loads every conftest.py from a test's folder up to the repository's root (the
    root's is the whole suite's: no network, fake AWS credentials). Each of them is what a
    test file's tests share; a conftest.py above the root is not read. A core outside the
    repository (the other tests' own layouts) is its own top."""
    repo = tmp_path / "repo"
    core = repo / "packages" / "core"
    _tests(
        core,
        **{
            "test_a.py": "def test_one():\n    pass\n",
            "deep/test_b.py": "def test_x():\n    pass\n",
        },
    )
    for folder in (tmp_path, repo, repo / "packages", core):
        (folder / "conftest.py").write_text("")
    monkeypatch.setattr(gate, "ROOT", repo)
    one, x = f"{PERIODS}.x_one", f"{PERIODS}.x_x"
    stats = {
        "tests_by_mangled_function_name": {
            one: ["tests/test_a.py::test_one"],
            x: ["tests/deep/test_b.py::test_x"],
        }
    }
    first = gate.digests(core, stats)
    for folder in (repo, repo / "packages", core):
        (folder / "conftest.py").write_text("import pytest\n")
        assert gate.tests_changed(first, gate.digests(core, stats)) == {one, x}, folder
        (folder / "conftest.py").write_text("")
    assert gate.tests_changed(first, gate.digests(core, stats)) == set()
    (tmp_path / "conftest.py").write_text("import pytest\n")  # above the root
    assert gate.tests_changed(first, gate.digests(core, stats)) == set()
    # The repository elsewhere: core is the top, and the conftest.py above it is not read.
    monkeypatch.setattr(gate, "ROOT", tmp_path / "elsewhere")
    first = gate.digests(core, stats)
    (repo / "conftest.py").write_text("import os\n")
    assert gate.tests_changed(first, gate.digests(core, stats)) == set()
    (core / "conftest.py").write_text("import os\n")
    assert gate.tests_changed(first, gate.digests(core, stats)) == {one, x}


def test_a_weakened_test_is_judged_again_on_the_full_run_and_its_module_s_score_falls(
    tmp_path, monkeypatch, capsys
):
    """2026-10-06 (d5): mutmut kept a killed mutant killed after the test that killed it
    changed. A full run tests again the mutants of each function whose tests changed;
    another function's verdicts stand."""
    from mutmut.stats import status_by_exit_code

    killed_code = next(c for c, s in status_by_exit_code.items() if s == "killed")
    lived_code = next(c for c, s in status_by_exit_code.items() if s == "survived")
    a, b = f"{PERIODS}.x_a", f"{PERIODS}.x_b"
    core = tmp_path
    _tests(core, **{"test_a.py": "def test_t():\n    assert 1 == 1\n", "test_b.py": ""})
    mutants = core / "mutants"
    meta = mutants / "core" / "query" / "plan" / "periods.py.meta"
    meta.parent.mkdir(parents=True)
    keys = {
        f"{a}__mutmut_1": killed_code,
        f"{a}__mutmut_2": killed_code,
        f"{b}__mutmut_1": killed_code,
    }
    meta.write_text(json.dumps({"exit_code_by_key": keys}))
    stats = {
        "tests_by_mangled_function_name": {
            a: ["tests/test_a.py::test_t"],
            b: ["tests/test_b.py::test_t"],
        }
    }
    (mutants / "mutmut-stats.json").write_text(json.dumps(stats))
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"target": 90, "modules": {"periods": {"score": 100.0}}}))
    (tmp_path / "equivalents.tsv").write_text("")
    for name, value in {
        "BASELINE": baseline,
        "EQUIVALENTS": tmp_path / "equivalents.tsv",
        "MUTMUT": core,
        "ROOT": tmp_path,
    }.items():
        monkeypatch.setattr(gate, name, value)
    # The weakened test kills nothing: mutmut, asked again, finds the mutants alive.
    weak = {"now": False}

    def mutmut_run(modules):
        data = json.loads(meta.read_text())
        codes = data["exit_code_by_key"]
        for key, code in codes.items():
            if code is None:
                codes[key] = lived_code if weak["now"] else killed_code
        meta.write_text(json.dumps(data))
        return 0

    def read(modules):
        codes = json.loads(meta.read_text())["exit_code_by_key"]
        return [mutant(k, status_by_exit_code[c]) for k, c in codes.items()]

    monkeypatch.setattr(gate, "_run", mutmut_run)
    monkeypatch.setattr(gate, "_mutants", read)
    assert gate.main(["--full"]) == 0  # the digests kept from here
    _tests(core, **{"test_a.py": "def test_t():\n    assert True\n"})
    weak["now"] = True
    assert gate.main(["--full"]) == 1
    out = capsys.readouterr().out
    assert "1 functions' tests changed: 2 mutants run again" in out
    assert "periods: 33.33% is below its baseline 100.00%" in out
    codes = json.loads(meta.read_text())["exit_code_by_key"]
    assert codes[f"{b}__mutmut_1"] == killed_code  # untouched: its tests did not change
    # Judged by its tests as they are now: the next full run tests nothing again.
    assert gate.main(["--full"]) == 1
    assert "tests changed" not in capsys.readouterr().out
    # Digests made another way are none to compare: recorded anew, nothing judged again.
    kept = json.loads((mutants / "gate-test-digests.json").read_text())
    stale = {"form": kept["form"] - 1, "functions": {f: "x" for f in kept["functions"]}}
    (mutants / "gate-test-digests.json").write_text(json.dumps(stale))
    assert gate.main(["--full"]) == 1
    assert "tests changed" not in capsys.readouterr().out
    assert json.loads((mutants / "gate-test-digests.json").read_text()) == kept
