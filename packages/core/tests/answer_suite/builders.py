"""Small typed catalogs for the answer suites; no expected values are derived here."""

from datetime import UTC, datetime

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from core.query.spec import QuerySpec

from .model import Reading


def column(name, type_, role, **kwargs):
    return ColumnKnowledge(name=name, type=type_, role=role, **kwargs)


def table(id_, columns, **kwargs):
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_,
        source_id="synthetic",
        database=database,
        name=name,
        columns=columns,
        role=kwargs.pop("role", "event"),
        **kwargs,
    )


def knowledge(tables, metrics=(), joins=()):
    return KnowledgeSnapshot(
        project_id="answer-suite",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        analysis_runs=[],
        tables=list(tables),
        metrics=list(metrics),
        joins=list(joins),
        code_domains=[],
        concepts=[],
    )


def metric(
    table_, name, label, aggregation=("count"), target=None, filters=(), over=None, **kwargs
):
    return MetricKnowledge(
        id=f"{table_}.{name}",
        name=name,
        label=label,
        table=table_,
        aggregation=aggregation,
        target_column=target,
        filters=list(filters),
        time_column=None,
        divide_by=over,
        **kwargs,
    )


def read(name, *measures, **kwargs):
    return Reading(name, QuerySpec(answerable=True, measures=list(measures), **kwargs))
