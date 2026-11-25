import http.client
import io
import ssl
import urllib.request

import pytest

from adapters.persistence import graph
from core.query.execution_trace import Trace, tracing


@pytest.mark.parametrize("fails", [False, True])
def test_timed_transport_keeps_https_defaults_and_error_behavior(monkeypatch, fails):
    metrics = {}
    trace = Trace({})
    reply = object()
    contexts = []

    def connect(self):
        contexts.append(self._context)
        if fails:
            raise TimeoutError("connection failed")

    def request(self, factory, req, *, context):
        connection = factory(req.host, context=context)
        connection.connect()
        return connection.getresponse()

    monkeypatch.setattr(http.client.HTTPSConnection, "connect", connect)
    monkeypatch.setattr(http.client.HTTPSConnection, "getresponse", lambda _: reply)
    monkeypatch.setattr(urllib.request.HTTPSHandler, "do_open", request)
    opener = graph._timed_opener(metrics)
    handler = next(h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler))
    with tracing(trace):
        if fails:
            with pytest.raises(TimeoutError):
                handler.https_open(urllib.request.Request("https://example.test"))
        else:
            assert handler.https_open(urllib.request.Request("https://example.test")) is reply
    assert contexts[0].verify_mode == ssl.CERT_REQUIRED and contexts[0].check_hostname
    assert metrics["connect_ms"] >= 0
    assert ("response_wait_ms" in metrics) is not fails
    assert trace.spans[0]["status"] == ("failed" if fails else "completed")


def test_timed_select_keeps_rows_and_never_traces_the_query(monkeypatch):
    from types import SimpleNamespace

    observed = []

    class Sign:
        def add_auth(self, request):
            request.headers["Authorization"] = "private"

    def open_request(request, *, timeout):
        observed.append((request, timeout))
        return io.BytesIO(b'{"results":{"bindings":[{"x":{"value":"1"}}]}}')

    monkeypatch.setattr(
        graph.boto3,
        "Session",
        lambda: SimpleNamespace(get_credentials=lambda: None, region_name="region"),
    )
    monkeypatch.setattr(graph, "SigV4Auth", lambda *args: Sign())
    monkeypatch.setattr(graph, "_timed_opener", lambda _: SimpleNamespace(open=open_request))
    trace, metrics = Trace({}), {}
    with tracing(trace):
        result = graph.select("endpoint", "SELECT private_customer_text", timings=metrics)
    assert result == [{"x": {"value": "1"}}]
    assert observed[0][1] == 20
    assert {"sign_ms", "request_ms", "body_read_ms"} <= metrics.keys()
    assert "private_customer_text" not in str(trace.payload())
    assert "Authorization" not in str(trace.payload())


def test_a_select_cut_short_says_so_with_what_the_server_wrote_last(monkeypatch):
    """Neptune stops streaming a query past its timeout after the first rows: the half
    of the JSON it sent is said as a cut answer, with its error code, never parsed into
    a JSONDecodeError that hides why (upstream 2026-11-19, a project's erasure)."""
    body = (
        b'{"head":{"vars":["g"]},"results":{"bindings":[{"g":{"type":"uri","value":"urn:a"}},'
        b'{"code":"TimeLimitExceededException","detailedMessage":"Operation terminated"}'
    )
    monkeypatch.setattr(graph, "_post", lambda *a, **k: body)
    with pytest.raises(graph.GraphResponseCut, match="TimeLimitExceededException"):
        graph.select("endpoint", "SELECT ?g WHERE { ?s ?p ?o }")


def test_a_whole_select_is_read_as_before(monkeypatch):
    body = b'{"head":{"vars":["g"]},"results":{"bindings":[{"g":{"value":"urn:a"}}]}}'
    monkeypatch.setattr(graph, "_post", lambda *a, **k: body)
    assert graph.select("endpoint", "SELECT ?g WHERE { ?s ?p ?o }") == [{"g": {"value": "urn:a"}}]
