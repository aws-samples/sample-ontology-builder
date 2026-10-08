"""A release from before core was its own folder (packages/core/src/knoria_core) read as
`core`: the scripts that run an older tree's code (rollback_check's reader, prompt_ab's
base side) import `core`, and the older tree names it `knoria_core`. Each `core.x` asked
for is the tree's `knoria_core.x` itself, the same module object, so its classes are the
ones the tree's other code makes."""

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

OLD = "knoria_core"


def old_layout(sources: Path) -> bool:
    """Whether a folder of sources (a tree's packages/core/src) holds the older name."""
    return (sources / OLD).is_dir()


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(
        self, name: str, path: object = None, target: ModuleType | None = None
    ) -> importlib.machinery.ModuleSpec | None:
        if name == "core" or name.startswith("core."):
            return importlib.util.spec_from_loader(name, self)
        return None

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType:
        return importlib.import_module(OLD + spec.name.removeprefix("core"))

    def exec_module(self, module: ModuleType) -> None:
        """The module ran when it was imported under its own name."""


def read_old_core_as_core() -> None:
    """From here, `import core.x` is `import knoria_core.x` (first: before this tree's own
    core, which the virtual environment puts on the path)."""
    if not any(isinstance(f, _Alias) for f in sys.meta_path):
        sys.meta_path.insert(0, _Alias())
