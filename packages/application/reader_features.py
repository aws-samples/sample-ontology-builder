"""Versioned promises made by this release's persisted-data readers.

Keep this module literal-only: rollback tooling reads its AST without importing the
target release. A version belongs here only while its consumer integration tests pass.
Implementation modules and function names may change without changing this contract.

Relationship choice v1: preserve stored reference ``via`` and option ``join_path``;
validate the saved choice against the current scoped knowledge; resume its exact spec
without learning a term or asking the model to choose again. Covered by
application/tests/test_join_selection.py and the persisted-choice rollback tests.
Versions are explicit, not a maximum: a future reader of v2 must still list v1 to
promise compatibility with v1 records.
"""

RELATIONSHIP_CHOICE_READER_VERSIONS = (1,)

# Membership v1 is retained in completed answers and saved QuerySpecs as well as
# unfinished questions. Once this reader is deployed, rollback keeps this floor;
# clearing pending questions cannot make an older reader safe.
MEMBERSHIP_READER_VERSIONS = (1,)
