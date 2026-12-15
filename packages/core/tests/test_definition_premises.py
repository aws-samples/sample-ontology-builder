"""Every metamorphic relation names the definitions it relies on (the rows of the
definition table in the compiler semantics fixture), and the table names each relation relying on
each: a definition changed, the relations to review are known."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).parents[3]
DEFINITIONS = ROOT / "scripts" / "gold_inputs" / "compiler_semantics.ko.txt"
RELATIONS = Path(__file__).parent / "oracle" / "test_metamorphic.py"


def _table() -> dict[str, set[str]]:
    """definition name -> the relations the table says rely on it."""
    text = DEFINITIONS.read_text(encoding="utf-8")
    section = text.split("#### 정의 표", 1)[1].split("\n### ", 1)[0]
    found = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0].startswith("`"):
            found[cells[0].strip("`")] = set(re.findall(r"M\d+", cells[4]))
    return found


def _premises() -> dict[str, set[str]]:
    """relation (M1 …) -> the definitions its tests' docstrings name (the list may wrap)."""
    tree = ast.parse(RELATIONS.read_text(encoding="utf-8"))
    found: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and (m := re.match(r"test_m(\d+)_", node.name)):
            doc = ast.get_docstring(node) or ""
            said = re.search(r"Premises \(compiler semantics\): (.+?)\.$", doc, re.M | re.S)
            assert said, f"{node.name} names no premise"
            names = set(re.findall(r"`([\w.]+)`", said.group(1)))
            found.setdefault(f"M{m.group(1)}", set()).update(names)
    return found


def test_each_relation_names_rows_of_the_definition_table_and_the_table_names_it_back():
    table = _table()
    premises = _premises()
    assert set(premises) == {f"M{i}" for i in range(1, 11)}
    for relation, names in premises.items():
        assert names <= set(table), (relation, names - set(table))
        for name in names:
            assert relation in table[name], f"{name} does not list {relation}"
    for name, relations in table.items():
        for relation in relations:
            assert name in premises[relation], f"{relation} does not name {name}"
