"""What the short words of a schema stand for (part of link). Where names are written short
throughout, a reference is named by the word its parent's key is (vsl, of vessel.vsl_id;
yd_in, of yard.yd_cd), and so is much that refers to no such key: another thing's status
(pay_sts, beside ord_status.sts_cd), how many clients there are (cln), the year a branch
opened (br_open_yr). Read from the schema's own table and key names, by their letters: no
dictionary of short forms, and nothing taken for said that the names leave open.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from enum import IntEnum

from core.analysis.link_columns import Column
from core.analysis.link_keys import KEY_SUFFIXES, _contracts, same_word

# A word a table's name begins with that names nothing else in the schema is how the
# warehouse writes a table's name (tb, dim), not what the table is of: where this many
# tables begin with it, or it is of so few letters.
PREFIX_TABLES = 3
PREFIX_LETTERS = 2


class Said(IntEnum):
    """How much of its parent a column's name says."""

    NOTHING = 0
    # The word the parent's key is named by, its table being of that one word (hlr, of
    # haulier.hlr_no; snd_cln, of clnt.cln_no).
    WORD = 1
    # That word, and before it those telling the table from others of the word (ord_sts,
    # of ord_status.sts_cd and not of cust_status.sts_cd).
    WHOLE = 2


def _core(name: str) -> str:
    """A column's name without the suffix a key's ends with (dep_prt of dep_prt_cd)."""
    head, sep, suffix = name.lower().rpartition("_")
    return head if sep and suffix in KEY_SUFFIXES else name.lower()


def _stands_for(short: str, name: str) -> bool:
    return same_word(short, name) or _contracts(short, name)


def _place(word: str, words: list[str]) -> int | None:
    """Where a table's name says what its key is named by: the last of its words from which
    `word` is the rest of it, whole or in short (sts in ord_status: 1; prt in port_list: 0)."""
    for at in reversed(range(len(words))):
        if _stands_for(word, words[at]) or _stands_for(word, "_".join(words[at:])):
            return at
    return None


class _Key:
    """A table's key as its name says it: `word`, what the key is named by ("" for one that
    is a suffix alone, port.code), and where the table's name says it (`at`)."""

    def __init__(self, table: str, name: str) -> None:
        name = name.lower()
        self.words = table.lower().split("_")
        self.word = "" if name in KEY_SUFFIXES else _core(name)
        self.at = _place(self.word, self.words) if self.word else len(self.words) - 1

    def said_by(self, part: str) -> bool:
        """Whether `part` of a column's name is the key's word, or its table's own."""
        if self.word:
            return same_word(part, self.word) or (
                self.at is not None and same_word(part, self.words[self.at])
            )
        return _stands_for(part, self.words[-1])


class ShortNames:
    """A schema's words, read from its columns: each its table's name, its own, and whether it
    is a key of its table (no value of it repeats)."""

    def __init__(self, columns: Iterable[tuple[str, str, bool]]) -> None:
        columns = list(columns)
        tables = {table.lower(): table.lower().split("_") for table, _, _ in columns}
        begun = Counter(words[0] for words in tables.values() if len(words) > 1)
        held = {word for _, name, _ in columns for word in name.lower().split("_")}
        self.prefixes = frozenset(
            word
            for word, count in begun.items()
            if (count >= PREFIX_TABLES or len(word) <= PREFIX_LETTERS)
            and word not in tables
            # What a table is of names its columns too, in full or in short (order_status
            # beside ord_no): a prefix names none.
            and not any(
                _stands_for(name, word) or (len(word) > 2 and _contracts(word, name))
                for name in held
            )
        )
        self._words = {w for words in tables.values() for w in words} - self.prefixes
        self._keys: dict[tuple[str, str], _Key] = {}
        # The word a table's own key is named by stands for that table (ctr, of
        # contract.ctr_no: no customer, whatever its letters).
        self._means: dict[str, set[str]] = defaultdict(set)
        for table, name, unique in columns:
            if unique and (key := self._read(table, name)).word and key.at is not None:
                self._means[key.word].add(key.words[key.at])

    @classmethod
    def of(cls, columns: Iterable[Column]) -> ShortNames:
        return cls((c.table, c.name, c.unique) for c in columns)

    def _read(self, table: str, name: str) -> _Key:
        if (table, name) not in self._keys:
            self._keys[(table, name)] = _Key(table, name)
        return self._keys[(table, name)]

    def _key(self, parent: Column) -> _Key:
        return self._read(parent.table, parent.name)

    def before(self, table: str, name: str) -> list[str]:
        """The words of a table's name that its key `name` leaves unsaid, those before the
        key's own: [ord] of ord_status.sts_cd, none of port.prt_cd or tb_port.prt_cd; every
        word of a table its key says nothing of."""
        key = self._read(table, name)
        return [w for w in key.words[: key.at] if w not in self.prefixes]

    def keys_table(self, parent: Column) -> bool:
        """Whether the column is named as its table's key is: after the table, whole or in
        short (prt_cd of port), not one a table's rows happen to differ by (its city)."""
        return self._key(parent).at is not None

    def in_short(self, parent: Column) -> bool:
        """Whether the key's word is short for its table's (hlr of haulier), not the table's
        name itself (shop of shops)."""
        key = self._key(parent)
        return bool(key.word) and key.at is not None and not same_word(key.word, key.words[key.at])

    def may_mean(self, parent: Column, other: Column) -> bool:
        """Whether the word the parent's key is named by may be short for the other's table or
        key as well (prt, of part.prt_no, for a port; not dept, of department.dept_cd, for a
        channel)."""
        mine, key = self._key(parent), self._key(other)
        word = mine.word or mine.words[-1]
        return any(_stands_for(word, said) for said in (*key.words, key.word) if said)

    def begins(self, parent: Column) -> set[str]:
        """The letters a word naming the parent's key begins with."""
        key = self._key(parent)
        said = [key.word, key.words[key.at] if key.at is not None else ""]
        return {word[0] for word in said if word}

    def _short_of(self, short: str, name: str) -> bool:
        """Whether `short` is `name` in short, and of no other word the tables are named by."""
        return _contracts(short, name) and all(
            same_word(word, name) for word in self._words if _contracts(short, word)
        )

    def _same(self, a: str, b: str) -> bool:
        """Whether two words name one thing."""
        return same_word(a, b) or any(
            same_word(x, y) or self._short_of(x, y) or self._short_of(y, x)
            for x in self._means.get(a, {a})
            for y in self._means.get(b, {b})
        )

    def unsaid(self, child: Column, parent: Column) -> bool:
        """Whether the parent's table is called by a word before its key's that neither the
        child's name nor its table says: the machine of machine_reason.reason_cd, to a
        product_reason. False of a table whose key is named by none of its words, and where
        the child's table is called by that word among others, no other table named before the
        key's (order_header.status and order_history.new_status, of order_status; not
        order_payment.payment_status)."""
        before = self.before(parent.table, parent.name)
        if not (before and self.keys_table(parent)):
            return False
        if self.says(child, parent)[0] is not Said.NOTHING:
            return False
        mine, role = child.table.lower().split("_"), _core(child.name).split("_")[:-1]
        spans = range(len(mine) - len(before) + 1)
        called = any(self._are(mine[at : at + len(before)], before) for at in spans)
        return not called or any(_stands_for(part, word) for part in role for word in self._words)

    def of_one_word(self, a: Column, b: Column) -> bool:
        """Whether two tables' keys are named by one word of both tables (vessel_spec.vsl_no
        and vessel.vsl_id; no clinic.cln_id and clnt.cln_no)."""
        one, other = self._key(a), self._key(b)
        if one.at is None or other.at is None:
            return one.at == other.at
        return self._same(one.words[one.at], other.words[other.at])

    def of_two_tables(self, child: Column, parent: Column) -> bool:
        """Whether both are their own tables' keys, by their names, and the tables are of
        different words: each names its own rows, not the other's."""
        return (
            child.unique
            and self.keys_table(child)
            and self.keys_table(parent)
            and not self.of_one_word(child, parent)
        )

    def _are(self, mine: list[str], theirs: list[str]) -> bool:
        return len(mine) == len(theirs) and all(
            self._same(a, b) for a, b in zip(mine, theirs, strict=True)
        )

    def says(self, child: Column, parent: Column) -> tuple[Said, bool]:
        """How much of the parent the child's name says, and whether more follows it (a role,
        yd_in; or what is said of the thing, br_open_yr). The words before the key's in the
        parent's table must stand before it in the child's name, or be what the child's own
        table is of where its name has nothing before it (orders.sts, of ord_status). A
        table's own key says its own table's rows: another's only where both are named by one
        word (vessel_spec.vsl_no, of vessel; clinic.cln_id is of no clnt)."""
        key, before = self._key(parent), self.before(parent.table, parent.name)
        if self.of_two_tables(child, parent):
            return Said.NOTHING, False
        mine = _core(child.name).split("_")
        spans = [(start, len(mine)) for start in range(len(mine))]
        # Followed by more, only where the thing is named first.
        spans += [(len(before), end) for end in range(len(mine) - 1, len(before), -1)]
        spot = next((s for s in spans if key.said_by("_".join(mine[slice(*s)]))), None)
        if spot is None:
            return Said.NOTHING, False
        start, end = spot
        if not before:
            return Said.WORD, end < len(mine)
        if start:
            whole = self._are(mine[max(0, start - len(before)) : start], before)
        else:
            whole = self._are(
                [w for w in child.table.lower().split("_") if w not in self.prefixes], before
            )
        return (Said.WHOLE if whole else Said.NOTHING), end < len(mine)
