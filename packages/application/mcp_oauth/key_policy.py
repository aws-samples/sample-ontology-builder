"""A retired signing key stays retired across application rollbacks."""

from application.mcp_oauth.connections import Record
from application.mcp_oauth.state import Key, StateStore

POLICY_KEY = Key("KEY_POLICY")


class KeyPolicy(Record):
    retired_kids: tuple[str, ...] = ()


def retired_keys(store: StateStore) -> frozenset[str]:
    snapshot = store.read(POLICY_KEY)
    if snapshot is None:
        return frozenset()
    return frozenset(KeyPolicy.model_validate(snapshot.value).retired_kids)
