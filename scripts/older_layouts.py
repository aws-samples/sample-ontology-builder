"""A release of an older layout read under the names this tree's scripts import. The
scripts that run an older tree's code (rollback_check's reader, prompt_ab's base side)
import `core`, `application` and `adapters`; an older tree names them otherwise:

- core was packages/core/src/knoria_core (before c9a93191): `core.x` is `knoria_core.x`.
- application's modules were knoria_api's (before the application step), and adapters'
  were application's or knoria_api's (before the adapters step): each is read from the
  module it was moved out of (MOVED), followed back until the tree has it.

Each name asked for is the older tree's module itself, the same module object, so its
classes are the ones the tree's other code makes. A name of a missing library that the
table does not know is refused, never read from this tree (the virtual environment puts
this tree's packages/ on the path)."""

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys
from collections.abc import Collection
from pathlib import Path
from types import ModuleType

OLD = "knoria_core"
# The libraries, each a folder of packages/ with its __init__.py (docs/ARCHITECTURE.md).
LIBRARIES = ("core", "application", "adapters")
# Each module moved, by its name now -> its name in the layout before the move. An adapters
# module holds what was split out of the module named (its other names stayed there).
MOVED: dict[str, str] = {
    "adapters.execution.analysis": "application.analysis.analysis",
    "adapters.execution.csv_import": "application.projects.csv_import",
    "adapters.execution.deployed_runner": "knoria_api.deployed_runner",
    "adapters.execution.document_pipeline": "application.documents.document_pipeline",
    "adapters.execution.evidence": "application.questions.evidence",
    "adapters.execution.lambdas": "application.lambdas",
    "adapters.execution.logs": "knoria_api.logs",
    "adapters.execution.ontop_engine": "application.questions.ontop_engine",
    "adapters.execution.paths": "application.questions.paths",
    "adapters.execution.project_deletion": "application.projects.project_deletion",
    "adapters.execution.question_starters": "application.questions.question_starters",
    "adapters.execution.source_catalog": "knoria_api.sources",
    "adapters.models.analysis": "application.analysis.analysis",
    "adapters.models.document_pipeline": "application.documents.document_pipeline",
    "adapters.persistence.analysis_store": "application.analysis.analysis_store",
    "adapters.persistence.artifacts": "application.artifacts",
    "adapters.persistence.change_store": "application.knowledge.change_store",
    "adapters.persistence.chat_store": "application.knowledge.chat_store",
    "adapters.persistence.csv_import": "application.projects.csv_import",
    "adapters.persistence.current_account": "application.projects.current_account",
    "adapters.persistence.document_store": "application.documents.document_store",
    "adapters.persistence.graph": "knoria_api.graph",
    "adapters.persistence.knowledge_store": "application.knowledge.knowledge_store",
    "adapters.persistence.leftovers": "application.projects.leftovers",
    "adapters.persistence.project_deletion": "application.projects.project_deletion",
    "adapters.persistence.question_store": "application.questions.question_store",
    "adapters.persistence.repository": "application.projects.repository",
    "adapters.persistence.source_store": "application.projects.source_store",
    "adapters.persistence.verified_store": "application.questions.verified_store",
    "adapters.warehouse.analysis": "application.analysis.analysis",
    "adapters.warehouse.csv_warehouse": "application.projects.csv_warehouse",
    "adapters.warehouse.project_deletion": "application.projects.project_deletion",
    "adapters.warehouse.source_access": "application.projects.source_access",
    "adapters.warehouse.source_catalog": "knoria_api.sources",
    "application.analysis.analysis": "knoria_api.analysis",
    "application.analysis.analysis_store": "knoria_api.analysis_store",
    "application.analysis.deadlines": "knoria_api.deadlines",
    "application.analysis.publish_reads": "knoria_api.publish_reads",
    "application.artifacts": "knoria_api.artifacts",
    "application.documents.document_pipeline": "knoria_api.document_pipeline",
    "application.documents.document_store": "knoria_api.document_store",
    "application.knowledge.change_store": "knoria_api.change_store",
    "application.knowledge.chat_store": "knoria_api.chat_store",
    "application.knowledge.knowledge_store": "knoria_api.knowledge_store",
    "application.lambdas": "knoria_api.lambdas",
    "application.projects.access": "knoria_api.access",
    "application.projects.csv_import": "knoria_api.csv_import",
    "application.projects.csv_warehouse": "knoria_api.csv_warehouse",
    "application.projects.current_account": "knoria_api.current_account",
    "application.projects.leftovers": "knoria_api.leftovers",
    "application.projects.project_deletion": "knoria_api.project_deletion",
    "application.projects.repository": "knoria_api.repository",
    "application.projects.source_access": "knoria_api.source_access",
    "application.projects.source_catalog": "knoria_api.sources",
    "application.projects.source_store": "knoria_api.source_store",
    "application.questions.comparison": "knoria_api.comparison",
    "application.questions.conversation_state": "knoria_api.conversation_state",
    "application.questions.cost_metrics": "knoria_api.cost_metrics",
    "application.questions.evaluation": "knoria_api.evaluation",
    "application.questions.evidence": "knoria_api.evidence",
    "application.questions.fallthroughs": "knoria_api.fallthroughs",
    "application.questions.local_time": "knoria_api.local_time",
    "application.questions.newest_data": "knoria_api.newest_data",
    "application.questions.ontop_engine": "knoria_api.ontop_engine",
    "application.questions.paths": "knoria_api.paths",
    "application.questions.pins": "knoria_api.pins",
    "application.questions.probe": "knoria_api.probe",
    "application.questions.question_intake": "knoria_api.question_intake",
    "application.questions.question_models": "knoria_api.question_models",
    "application.questions.question_runner": "knoria_api.question_runner",
    "application.questions.question_starters": "knoria_api.question_starters",
    "application.questions.question_store": "knoria_api.question_store",
    "application.questions.question_terms": "knoria_api.question_terms",
    "application.questions.replay": "knoria_api.replay",
    "application.questions.scoped_sql": "knoria_api.scoped_sql",
    "application.questions.small_talk": "knoria_api.small_talk",
    "application.questions.verified_store": "knoria_api.verified_store",
    "application.settings": "knoria_api.settings",
}


def old_layout(sources: Path) -> bool:
    """Whether a folder of sources (a tree's packages/core/src) holds the older core name."""
    return (sources / OLD).is_dir()


def missing_in(tree: Path) -> set[str]:
    """The libraries an older tree does not have as folders."""
    return {name for name in LIBRARIES if not (tree / "packages" / name / "__init__.py").exists()}


def older(name: str, missing: Collection[str]) -> str | None:
    """The name a module has in a tree missing those libraries (None: none known)."""
    while name.partition(".")[0] in missing:
        if name == "core" or name.startswith("core."):
            name = OLD + name.removeprefix("core")
        elif name in MOVED:
            name = MOVED[name]
        else:
            return None
    return name


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, missing: Collection[str]) -> None:
        self.missing = set(missing)

    def find_spec(
        self, name: str, path: object = None, target: ModuleType | None = None
    ) -> importlib.machinery.ModuleSpec | None:
        if name.partition(".")[0] not in self.missing:
            return None
        if older(name, self.missing) is not None:
            return importlib.util.spec_from_loader(name, self)
        if any(moved.startswith(f"{name}.") for moved in MOVED):
            # A package of moved modules (application, application.questions): a module
            # of its own holding them.
            return importlib.util.spec_from_loader(name, self, is_package=True)
        raise ModuleNotFoundError(f"{name}: the older tree has no such module", name=name)

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType:
        found = older(spec.name, self.missing)
        if found is None:
            package = ModuleType(spec.name)
            package.__path__ = []
            return package
        return importlib.import_module(found)

    def exec_module(self, module: ModuleType) -> None:
        """The module ran when it was imported under its own name."""


def read_older_names(missing: Collection[str]) -> None:
    """From here, a module of a missing library is read from where the older tree has it
    (first: before this tree's own, which the virtual environment puts on the path)."""
    if missing and not any(isinstance(f, _Alias) for f in sys.meta_path):
        sys.meta_path.insert(0, _Alias(missing))
