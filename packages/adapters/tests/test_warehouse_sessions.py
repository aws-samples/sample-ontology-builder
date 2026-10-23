"""A source's queries share one session and one Athena client (2026-10-23 review S, F):
made for every query, they took about 0.4 s of each, inside the evaluation's lock."""

from adapters.warehouse import analysis, athena


class Source:
    """A source as the query path reads it: its project, id and access."""

    project_id, id, config = "p", "s", None


class _Session:
    def __init__(self):
        self.clients = 0

    def client(self, name):
        self.clients += 1
        return object()


def test_queries_of_one_source_and_policy_share_a_session_and_its_athena_client(monkeypatch):
    made: list[tuple[str, str | None]] = []

    def session_for(source, policy):
        made.append((source.id, policy))
        return _Session()

    monkeypatch.setattr(analysis, "session_for", session_for)
    monkeypatch.setattr(analysis, "_SESSIONS", {})
    source = Source()
    first = analysis._session(source, None)
    assert analysis._session(source, None) is first
    # Another policy (a scoped person's) is its own session.
    assert analysis._session(source, "scoped") is not first
    assert made == [(source.id, None), (source.id, "scoped")]
    # Kept no longer than its credentials are sure to last.
    monkeypatch.setattr(analysis, "SESSION_KEPT_S", 0.0)
    assert analysis._session(source, None) is not first

    assert athena.athena_client(first) is athena.athena_client(first)
    assert first.clients == 1
