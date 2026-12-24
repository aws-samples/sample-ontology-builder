"""knoria_ops's main() only parses and runs the command named: every subcommand reaches
the function of its own (scripts/ops/), with its arguments, and nothing else runs."""

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import knoria_ops
    import ops
finally:
    sys.path.pop(0)

# Each command: the module of ops/ that holds it, and the function that runs it.
RUNS = {
    "sources": ("analysis", "sources"),
    "analyze": ("analysis", "analyze_source"),
    "run": ("analysis", "show_run"),
    "republish": ("analysis", "republish_run"),
    "scope-probe": ("analysis", "scope_probe"),
    "document": ("analysis", "analyze_document"),
    "analysis-run-bodies": ("analysis", "move_run_bodies"),
    "ask": ("questions", "ask_questions"),
    "fallthroughs": ("questions", "fallthroughs_report"),
    "timeline": ("questions", "question_timeline"),
    "knowledge-path": ("questions", "question_knowledge"),
    "evaluate": ("evaluation", "evaluate_cases"),
    "probe": ("evaluation", "probe_shapes"),
    "replay": ("evaluation", "replay_report"),
    "gold-sheet": ("evaluation", "gold_sheet"),
    "golden-capture": ("evaluation", "golden_capture"),
    "accept-proposal": ("knowledge", "accept_proposal"),
    "apply-edits": ("knowledge", "apply_edits"),
    "partitions": ("knowledge", "measure_family_partitions"),
    "json-fields": ("knowledge", "refresh_json_fields"),
    "leftovers": ("leftovers", "list_leftovers"),
    "delete-leftovers": ("leftovers", "delete_listed"),
    "versions": ("versions", "list_versions"),
    "diff-versions": ("versions", "diff_knowledge"),
    "compare-versions": ("versions", "compare_versions"),
    "carried": ("versions", "carried_edits"),
    "prompts-push": ("prompts", "push_set"),
    "prompts-list": ("prompts", "list_sets"),
    "prompts-apply": ("prompts", "apply_set"),
    "promote": ("versions", "decide_version"),
    "discard": ("versions", "decide_version"),
    "inventory": ("copying", "inventory"),
    "warehouse-copy": ("copying", "copy_step"),
    "file-import": ("files", "file_import"),
    "live-env": ("stack", "live_env"),
    "cost": ("stack", "question_cost"),
    "csp-reports": ("stack", "csp_reports"),
    "index-pending": ("stack", "index_pending_changes"),
    "hold-conversations": ("stack", "hold_conversations"),
    "search-backfill": ("stack", "search_backfill"),
    "search-cards": ("stack", "search_cards"),
    "about-backfill": ("stack", "about_backfill"),
    "links-backfill": ("stack", "links_backfill"),
    "links-synonyms": ("stack", "links_synonyms"),
    "hierarchy-propose": ("stack", "hierarchy_propose"),
    "apply-pending": ("knowledge", "apply_pending"),
    "same-rows": ("knowledge", "read_same_rows"),
    "graph-quality": ("stack", "graph_quality"),
    "knowledge-index": ("stack", "knowledge_index"),
    "search-retokenize": ("stack", "search_retokenize"),
    "search-smoke": ("stack", "search_smoke"),
    "cases-index": ("stack", "cases_index"),
    "texts-backfill": ("stack", "texts_backfill"),
    "formulas-backfill": ("stack", "formulas_backfill"),
    "document-words": ("stack", "document_words"),
    "knowledge-readiness": ("stack", "knowledge_readiness"),
    "graph-refresh": ("stack", "graph_refresh"),
    "web-probe": ("web", "web_probe"),
}


def _commands() -> dict[str, argparse.ArgumentParser]:
    parser = knoria_ops.build_parser()
    [commands] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    return dict(commands.choices)


def _value(action: argparse.Action) -> str:
    if action.choices:
        return str(next(iter(action.choices)))
    return "1" if action.type in (int, float) else "x"


def _least(command: argparse.ArgumentParser) -> list[str]:
    """The fewest arguments the command parses: its positionals, its required options."""
    argv: list[str] = []
    for action in command._actions:
        if isinstance(action, argparse._HelpAction) or action.nargs == "?":
            continue
        if action.option_strings and not action.required:
            continue
        count = action.nargs if isinstance(action.nargs, int) else 1
        argv += [*action.option_strings[:1], *[_value(action)] * count]
    return argv


def test_every_command_is_one_of_its_group_s():
    assert set(_commands()) == set(RUNS)


@pytest.mark.parametrize("name", sorted(RUNS))
def test_each_command_runs_its_own_function_with_its_arguments(monkeypatch, name):
    group, function = RUNS[name]
    ran: list[argparse.Namespace] = []
    for other_group, other in set(RUNS.values()):
        monkeypatch.setattr(getattr(ops, other_group), other, ran.append)
    argv = _least(_commands()[name])
    monkeypatch.setattr(sys, "argv", ["knoria_ops.py", name, *argv])
    knoria_ops.main()
    [args] = ran
    assert args.command == name
    assert args.handler is getattr(getattr(ops, group), function)
