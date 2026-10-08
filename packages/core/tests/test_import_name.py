"""The core package is imported as `core`, its folder (packages/core): a short name no
installed distribution may take, or `import core` would read another's code, or ours
another's. The name is ours while no distribution but knoria-core ships a top-level
`core` (importlib.metadata reads every installed one's files)."""

import importlib.util
from importlib.metadata import packages_distributions
from pathlib import Path

CORE = Path(__file__).parents[1]
OURS = {"core": {"knoria-core"}}


def test_no_installed_distribution_but_ours_ships_our_import_names():
    shipped = packages_distributions()
    for name, ours in OURS.items():
        assert set(shipped.get(name, [])) <= ours, name


def test_import_core_is_this_folder():
    found = importlib.util.find_spec("core")
    assert found is not None and found.origin is not None
    assert Path(found.origin).resolve() == (CORE / "__init__.py").resolve()
