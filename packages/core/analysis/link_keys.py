"""What a column's name and numbers say of a key (part of link): the names tables give
their own row numbers (row_numbers), a child's name pointing at its parent's key
(names_agree), a numeric domain filling its range as keys counted from 1 do (_dense).
"""

import re
from collections import defaultdict
from collections.abc import Iterable

from core.analysis.link_columns import Column
from core.sources.json_files import POSITION

# How many letters one form of a word may run past another (order, orders; category,
# categories): an ending, whatever the language writes it with.
ENDING_LETTERS = 3


def same_word(a: str, b: str) -> bool:
    """Whether `a` and `b` are one word in two forms: the same, or alike but for an
    ending: they share every letter of the shorter but perhaps its last, and the longer
    runs at most ENDING_LETTERS past what they share (order, orders; category,
    categories; address, addresses), in letters (t001 and t002, fact0 and fact5 are
    two names). Read from the letters alone, no language's rules: a word of three
    letters or fewer is only itself."""
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    if len(short) <= 3:
        return False
    shared = 0
    for x, y in zip(short, long, strict=False):
        if x != y:
            break
        shared += 1
    ending = short[shared:] + long[shared:]
    return shared >= len(short) - 1 and len(long) - shared <= ENDING_LETTERS and ending.isalpha()


def _heads(name: str) -> list[str]:
    """What a name holds before each of its separators, the longest first
    (guild_member_id: guild_member, guild)."""
    parts = name.split("_")
    return ["_".join(parts[:k]) for k in range(len(parts) - 1, 0, -1)]


def _tails(name: str) -> list[str]:
    """What a name holds after each of its separators, itself first (buyer_customer:
    buyer_customer, customer)."""
    parts = name.split("_")
    return ["_".join(parts[k:]) for k in range(len(parts))]


def names_table(word: str, table: str) -> bool:
    """Whether `word` names `table`: its name, or the last word of it, in either form
    (same_word: guild_member of guild_members, member of guild_members)."""
    table = table.lower()
    return same_word(word, table) or same_word(word, table.rsplit("_", 1)[-1])


def _stem(name: str, table: str) -> str:
    """The name without a prefix that stands for its table (l_orderkey of lineitem,
    ps_partkey of partsupp: letters of the table's name, in order, from its first)."""
    head, sep, rest = name.partition("_")
    if not sep or not rest or not 1 <= len(head) <= 3 or not table.startswith(head[0]):
        return name
    letters = iter(table)
    return rest if all(ch in letters for ch in head) else name


# How far past a sampled domain's ends its values may be: this many sample spacings. The
# true end lies past the end of n values drawn from the range by more than t spacings
# about once in e^t: at 3, one end in 20, and a child whose values crowd that end (the
# newest users' events) fell outside one run in a few (on a warehouse copy, a user
# master's sampled ids stopped 4.3 spacings short of a child's newest, and its join was
# lost to a run's sample). At 7, once in 1,100; counts of a row's own (1 to 7 beside
# keys from 100001) lie thousands of spacings away.
RANGE_SPACINGS = 7


def _numbers(column: Column) -> list[int]:
    """The column's numbers as read: its profile's, and its sketch's, drawn by hash over
    the whole partition (a profile's sample may stop short of the table's end)."""
    seen = {v.value for v in column.profile.values} | set(getattr(column, "values", ()) or ())
    return [int(v) for v in seen if _INTEGER_TEXT.match(v)]


def _counts_rows(child: Column, parent: Column) -> bool:
    """Whether the child's numbers count something of its own (a line's number within its
    order, 1 to 7) rather than name the parent's keys: they are the first few of the
    parent's numbers, every one from its lowest on, a part of what the parent holds; or
    they fall outside the parent's range. A sample of the parent's keys is neither."""
    if getattr(child, "profile", None) is None or getattr(parent, "profile", None) is None:
        return True
    mine, theirs = sorted(set(_numbers(child))), _numbers(parent)
    if not mine or not theirs:
        return True
    low, high = min(theirs), max(theirs)
    # A reference's numbers are the parent's: within its range, which a sample of its
    # values knows only to about the spacing of the sample (a few of those either side);
    # values read whole know it exactly. 1 to 7 beside keys 0 to 4 or from 100001 on is
    # not within it.
    margin = 0 if parent.complete else RANGE_SPACINGS * (high - low) / max(1, len(theirs))
    if sum(low - margin <= n <= high + margin for n in mine) < 0.9 * len(mine):
        return True
    first = mine == list(range(mine[0], mine[0] + len(mine))) and mine[0] - low <= 1
    return first and len(mine) <= 0.5 * max(parent.profile.distinct, len(set(theirs)))


def row_numbers(columns: Iterable[Column]) -> frozenset[str]:
    """Names each table gives its own row number, read from the schema: a name that is
    the unique, dense, single-column key of two or more tables (id, seq, sn, no), where
    ever its numbering starts, says only which row of its own table it is; so is one of
    a single table that other tables name by the table's name before it (users.id
    beside user_id, guild_members.id beside buyer_guild_member_id). A name naming a
    table (user_id) is a reference's. A subject's id a table
    issues and others repeat (a guid) may be learned so too: a column repeating it is
    still judged a reference (names_agree). So is the suffix tables end their own key
    with after their name (no, of customer_no and product_no): a reference ending in it
    names its parent by what comes before it (names_agree), not by the suffix."""
    columns = list(columns)
    names = {c.table.lower() for c in columns}
    tables: dict[str, set[str]] = defaultdict(set)
    # What follows a table's own name in its key (the no of customer_no in customer):
    # held by two or more tables, it is how the warehouse names its keys, not a name.
    suffixes: dict[str, set[str]] = defaultdict(set)
    for column in columns:
        name = column.name.lower()
        key = column.unique and _numeric(column) and _dense(column)
        mine = next((h for h in _heads(name) if names_table(h, column.table)), None)
        if mine is not None:
            if key:
                suffixes[name[len(mine) + 1 :]].add(column.table_id)
            continue
        if any(names_table(h, t) for h in _heads(name) for t in names):
            continue
        if key:
            tables[name].add(column.table_id)
    # A key of one table, referred to by the table's name before its own.
    keys = {(c.table_id, c.name.lower()): c for c in columns}
    referred = {
        name
        for name, held in tables.items()
        if len(held) == 1
        and any(
            c.table_id not in held
            and c.name.lower().endswith(f"_{name}")
            and _names_parent(c.name.lower()[: -len(name) - 1], keys[(next(iter(held)), name)])
            for c in columns
        )
    }
    learned = [*tables.items(), *suffixes.items()]
    return frozenset({*referred, *(name for name, held in learned if len(held) >= 2)})


def _named_after(name: str, table: str) -> bool:
    """Whether a column's name begins with a table's name (a_no of table a): read from
    the schema's table names, as row_numbers reads them."""
    return any(names_table(h, table) for h in _heads(name.lower()))


def _names_parent(prefix: str, parent: Column) -> bool:
    """Whether `prefix` names the parent's table, a role perhaps before it (buyer_customer
    of customers, guild_member of guild_members)."""
    return any(names_table(tail, parent.table) for tail in _tails(prefix))


# What a reference's name ends in after the table it names (vendor_id, order_no).
KEY_SUFFIXES = frozenset({"id", "no", "seq", "sn", "key", "cd", "code"})


def names_agree(child: Column, parent: Column, own: frozenset[str] = frozenset()) -> bool:
    """Whether the child column's name points at the parent column: the same name
    (player_id -> player_id), a role before it (buyer_player_id -> player_id), the
    same name after each table's own prefix (l_orderkey -> o_orderkey), or, when the
    parent's key is a name tables give their own row number (`own`: id, seq), the
    parent table's name before it (guild_member_id -> guild_members.id,
    buyer_customer_seq -> customer.seq). Two columns of such a name are each their
    own table's row number, not a reference; nor is one merely ending in it (part_seq
    is no customer's seq)."""
    c, p = child.name.lower(), parent.name.lower()
    if p in own:
        if c == p:
            # A column of the parent key's name refers to it unless it counts rows of
            # its own (a line's number within its order). Whether it is a reference or
            # another table's own key of the same name is measured (two_own_keys): a
            # sample reads a key repeated now and then (a user's characters) as unique.
            return not _counts_rows(child, parent)
        for joint in ("_", ""):
            if c != p and c.endswith(f"{joint}{p}"):
                prefix = c[: len(c) - len(joint) - len(p)]
                if prefix and _names_parent(prefix, parent):
                    return True
        return False
    # Two references to one table's row number, whatever role each names it in
    # (sold_part_seq of a line, offered_part_seq of an offer: both a part).
    for number in own:
        tail = f"_{number}"
        referred = [
            name[: -len(tail)].rsplit("_", 1)[-1]
            for name in (c, p)
            if name.endswith(tail) and len(name) > len(tail)
        ]
        if len(referred) == 2 and referred[0] == referred[1]:
            return True
    if c == p or c.endswith(f"_{p}"):
        return True
    cs, ps = _stem(c, child.table.lower()), _stem(p, parent.table.lower())
    return (cs, ps) != (c, p) and ps not in own and (cs == ps or cs.endswith(f"_{ps}"))


# What a reference's name holds after what it names, beside KEY_SUFFIXES: a word for
# referring (custref, devlink, risk_join). The short ones (id, no, sn, cd) only end it:
# within a name they are letters of a word (valid, notes).
REFERENCE_WORDS = KEY_SUFFIXES | frozenset({"ref", "link", "rel", "join", "tie", "assoc", "fk"})
# A role after the reference word (lightreadrefobserved: the reading observed) is a word.
_ROLE_LENGTH = 3
_SEPARATORS = re.compile(r"[^a-z0-9]")


def _contracts(short: str, name: str) -> bool:
    """Whether `short` is written as a contraction of `name`: its first letter, then
    some of its other letters in order (comm of communication, pb of powerbattery,
    mdata of marketdata). Two letters at least: one stands for anything."""
    if len(short) < 2 or not name.startswith(short[0]):
        return False
    rest = iter(name[1:])
    return all(ch in rest for ch in short[1:])


def _named_in_short(head: str, mine: str) -> list[str]:
    """What `head` may name: all of it, or what follows a contraction of its own
    table's name (`mine`: the comm of cabincomm, in cabinenvironment)."""
    return [head, *(head[k:] for k in range(2, len(head) - 1) if _contracts(head[:k], mine))]


def abbreviated_reference(
    child: str, child_table: str, parent: str, parent_table: str, *, by_table: bool = False
) -> bool:
    """Whether the child's name is a reference to the parent written in short: what it
    names contracted (devlink -> devices.devkey, risktie -> riskmanagement.risktrace,
    mdataref -> marketdata.marketdatanode), perhaps after a contraction of its own
    table's name (cabincommref of cabinenvironment -> communication.commregistry), then
    a reference word (REFERENCE_WORDS), perhaps a role after it (envreadrefobserved).
    What it names is read against the parent column's name and its table's; `by_table`,
    its table's alone (rec of reclink names recommendations.reckey by its table, and
    systemperformance.rectrace only by a column's name).

    A schema whose keys are all numbered alike (every table's 101, 102, ...) leaves
    nothing but the names to tell a reference from a coincidence of values
    (_by_value_alone): one written in short is a name pointing at its parent all the
    same. The measurement then decides, as for any name that agrees."""
    # A number ending the name tells two references apart (seshlink2), not what it names.
    c = re.sub(r"\d+$", "", _SEPARATORS.sub("", child.lower()))
    table = _SEPARATORS.sub("", parent_table.lower())
    column = _SEPARATORS.sub("", parent.lower())
    mine = _SEPARATORS.sub("", child_table.lower())
    # A name written in words (supplier_ref, beside a vendor's supplier_code) is read by
    # names_agree's conventions, which say what its words name; here only for the table
    # it names. One written as one word (seshlink, txref) is read for the column too.
    one_word = _SEPARATORS.search(child.lower()) is None
    for word in REFERENCE_WORDS:
        at = c.rfind(word)
        while at > 0:
            head, tail = c[:at], c[at + len(word) :]
            placed = not tail or (len(word) > 2 and len(tail) >= _ROLE_LENGTH)
            # A name of its own table in short is the table's own key (reckey of
            # recommendations, place_id of place): a reference only to a table it names
            # as a whole as well, never by what is left of it (the ce of place).
            own = _contracts(head, mine)
            targets = [table] if by_table or own or not one_word else [table, column]
            named = [head] if own else _named_in_short(head, mine)
            if placed and any(_contracts(n, target) for n in named for target in targets):
                return True
            at = c.rfind(word, 0, at)
    return False


def names_in_short(child: Column, parent: Column) -> bool:
    """Whether the child column names the parent column in short (abbreviated_reference).
    Kept beside names_agree, not within it: a contraction is evidence where values alone
    are none (numbers every table counts alike), not a name to join days or lines by."""
    return abbreviated_reference(child.name, child.table, parent.name, parent.table)


def names_table_key(child: str, parent: Column) -> bool:
    """The parent table's name, alone (patient of patients) or with a key's suffix
    (vendor_id), the parent column unique
    under any name (a vendor's business_entity_id, an id vendors, people and stores
    share), or what the parent's key itself names (performing_shop of workshops.shop_id):
    the parent's row by the name of what it is. Evidence beside values already
    shared, not a candidate by itself (a table's other unique columns are named so too)."""
    if not parent.unique:
        return False
    # The table's name alone, as a record names what it is of (patient of patients,
    # payer of payers).
    if _names_parent(child.lower(), parent):
        return True
    # The table's name and the word the parent key's own name ends in (vendor_id of
    # business_entity_id): the key named by what it is of, read from the schema.
    head, sep, suffix = child.lower().rpartition("_")
    ends = suffix == parent.name.lower().rsplit("_", 1)[-1]
    if sep and head and ends and _names_parent(head, parent):
        return True
    return _names_what_the_key_does(child.lower(), parent)


def _key_subject(parent: Column) -> str:
    """What the parent's key names, before its suffix (shop of shop_id); "" where its name
    has no such form."""
    subject, sep, suffix = parent.name.lower().rpartition("_")
    return subject if sep and suffix in KEY_SUFFIXES else ""


def _names_what_the_key_does(child: str, parent: Column) -> bool:
    """Whether the child's name is what the parent's key names before its suffix (shop of
    shop_id), a role perhaps before it (performing_shop), whatever the parent's table is
    called (workshops). Numbers are held by a key they do not refer to (a player_level of
    1 to 60 in a table of stages keyed by level_id): of those, only where the table's own
    name ends in that word too (workshops, of shop_id)."""
    subject = _key_subject(parent)
    if not subject or not any(same_word(tail, subject) for tail in _tails(child)):
        return False
    table = parent.table.lower()
    return not _numeric(parent) or any(
        same_word(table[k:], subject) for k in range(len(table) - len(subject) + 1)
    )


def _table_in_short(subject: str, parent: Column) -> bool:
    """Whether `subject` is the parent table's name, or what it ends in, written in short
    (hlr of haulier, cln of tb_clnt), and not the name itself (shop of shops)."""
    return any(
        _contracts(subject, tail) and not same_word(subject, tail)
        for tail in _tails(parent.table.lower())
    )


def names_key_in_short(child: Column, parent: Column) -> bool:
    """Whether a column of numbers is named by the word its parent's key is, a role perhaps
    before it, that word the parent table's own name in short (hlr of haulier.hlr_no,
    snd_cln of clnt.cln_no): in a schema of short names, what performing_shop is of
    workshops.shop_id (_names_what_the_key_does). Never the first few of the parent's
    numbers (_counts_rows: a line's number within its order). A few letters may stand for
    another thing: more is asked of the values beside such a name
    (link_relationships.asked_of_values, unconfirm_counts)."""
    subject = _key_subject(parent)
    return (
        bool(subject)
        and parent.unique
        and any(same_word(tail, subject) for tail in _tails(child.name.lower()))
        and _table_in_short(subject, parent)
        and _numeric(parent)
        and not _counts_rows(child, parent)
    )


def names_key_and_role(child: Column, parent: Column) -> bool:
    """Whether the child's name is what the parent's key names, its role after it (yd_in
    and yd_out of yard.yd_cd, hnd_a and hnd_z of handler.hnd_id). What a table says of the
    thing is named so too (yd_grade, hnd_age): evidence only beside the key's own values
    past coincidence (link_relationships.asked_of_values, holds_codes), and between numbers
    only where the table is named by that word and no measure holds the key's (near_zero)."""
    subject = _key_subject(parent)
    if not subject or not parent.unique:
        return False
    if not any(same_word(head, subject) for head in _heads(child.name.lower())):
        return False
    return not _numeric(parent) or (
        (_names_what_the_key_does(subject, parent) or _table_in_short(subject, parent))
        and not near_zero(parent)
        and not _counts_rows(child, parent)
    )


_INTEGER_TEXT = re.compile(r"^-?\d{1,18}$")
# A numeric domain holding at least this share of the integers in its range is dense.
DENSE_SHARE = 0.5


def _numeric(column: Column) -> bool:
    """Integers, declared so or written as text: every value the profile saw is one."""
    if _integer(column):
        return True
    values = [v.value for v in column.profile.values if column.keeps(v.value)]
    return bool(values) and all(_INTEGER_TEXT.match(v) for v in values)


def _dense(column: Column) -> bool:
    """A numeric domain filling most of its range, as keys counted from 1 do: every
    small integer of another column falls in it, so holding them says nothing. The
    range is read from the profile's values (a sample of the distinct ones)."""
    numbers = [int(v.value) for v in column.profile.values if _INTEGER_TEXT.match(v.value)]
    if not numbers:
        return False
    span = max(numbers) - min(numbers) + 1
    return max(column.distinct, len(numbers)) >= DENSE_SHARE * span


def near_zero(column: Column) -> bool:
    """Whether a measure of anything falls among the column's numbers: a range they fill
    (_dense) that begins no further from zero than it runs (ages among 11 to 70). Keys of
    3001 to 3049 are none such, nor are 25 of the numbers from 11 to 92."""
    numbers = _numbers(column)
    if not numbers:
        return True
    low, high = min(numbers), max(numbers)
    return low <= high - low and _dense(column)


# A count runs from 1: where a key's numbers begin past this share of their highest, more
# of a count's fall below them than a reference's may (link_relationships.CODES_FOUND).
COUNT_STARTS = 0.1


def counted_from_one(column: Column) -> bool:
    """Whether a count of anything falls among the column's numbers: a range they fill
    (_dense) from 1, or from so near it that a count's first numbers are few (2 to 70)."""
    numbers = _numbers(column)
    if not numbers:
        return True
    return min(numbers) <= 1 + COUNT_STARTS * max(numbers) and _dense(column)


# The chance under which numbers so close together were not picked among a key's.
CROWDED = 0.001


def spread_over(child: Column, parent: Column) -> bool:
    """Whether the child's numbers lie over the key's range as picks among its keys do. A
    count or a measure crowds into a part of it (a staff of 3 to 60 among employees 1 to
    500, a year among events 1 to 2,331): k picks fall within a part g of the range about
    k * g^(k-1) of the time (CROWDED)."""
    mine, keys = set(_numbers(child)), _numbers(parent)
    if not mine or not keys:
        return False
    part = (max(mine) - min(mine) + 1) / (max(keys) - min(keys) + 1)
    return part >= 1 or len(mine) * part ** (len(mine) - 1) >= CROWDED


def element_position(column: Column, arrays: frozenset[str] = frozenset()) -> bool:
    """A column that only numbers an element's place in its list: the JSON importer's
    (json_files.POSITION, 0 based), or, in a table of an array's elements (`arrays`:
    the tables holding their parent's key, json_files.PARENT_ID), the source's own
    position of it, as its numbers show one: counted from 0 or 1 over its range
    (_dense), whatever its name (itemIndex, ordinal). Two of them hold one another's
    values whatever lists they number: no reference (a level counted alike in two
    arrays' elements is none either). Elsewhere a column so numbered may be one (a
    pick's slot_idx of the slots numbered so), and is judged as any."""
    if column.name == POSITION:
        return True
    if column.table_id not in arrays or not _numeric(column) or not _dense(column):
        return False
    numbers = [int(v.value) for v in column.profile.values if _INTEGER_TEXT.match(v.value)]
    return min(numbers) in (0, 1)


def _integer(column: Column) -> bool:
    return column.profile.type.lower().startswith(("bigint", "int", "smallint", "tinyint"))
