"""knoria_ops's commands, a module for each group of them: each adds its subcommands to
the parser (`add`), every one with the function that runs it (its `handler`). They reach
the deployed stack through knoria_ops's helpers, imported where a command runs: run as a
script, knoria_ops is that module, and a test's stand-in for one of them is the one used.

    analysis    sources, analyze, run, republish, scope-probe, document
    questions   ask, fallthroughs
    evaluation  evaluate, probe, replay, gold-sheet, golden-capture
    versions    versions, diff-versions, compare-versions, carried, promote, discard
    knowledge   accept-proposal, apply-edits, apply-pending, partitions, json-fields, same-rows
    copying     inventory, warehouse-copy
    files       file-import
    stack       live-env, cost, csp-reports, index-pending, hold-conversations,
                search-backfill, search-cards, about-backfill, links-backfill, links-synonyms,
                hierarchy-propose, graph-quality, search-smoke,
                search-retokenize, knowledge-index, cases-index, texts-backfill,
                formulas-backfill, document-words,
                knowledge-readiness, graph-refresh
    leftovers   leftovers, delete-leftovers
    web         web-probe
"""

import argparse

type Commands = argparse._SubParsersAction[argparse.ArgumentParser]
