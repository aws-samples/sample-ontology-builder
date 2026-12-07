"""A member whose scope is narrowed after they asked is shown none of what their answers
read: before, an answer kept its rows and SQL, and every read of it (the question, the
conversation's history) served them as computed under the scope it was asked with.
Now each read holds the answer to the scope as it is (answer_scope): one that read a
table no longer allowed, or a column now denied, is the question alone, said withheld
(access.narrowed). An owner, who reads all of the data, is shown theirs as they are.
"""

import json

import pytest

from application.projects.access import Role
from core.analysis.athena import QueryResult
from packages.apps.api.tests.conftest import Scoped

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"
# The answer's table by its physical name, as SQL reads it; the knowledge names it by its
# id (table_id): in legacy knowledge the same name, in scoped a registry id.
TABLE = ROWS_METRIC.rsplit(".", 1)[0]
COUNTED = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
# The figure the answer found: nowhere in what a narrowed member is served.
FIGURE = "424242"


@pytest.fixture(autouse=True, params=["legacy", "scoped-v1"])
def identifier_format(request, monkeypatch):
    """Each case on knowledge of either identifier format: a project's first analysis
    is scoped; legacy is the knowledge written before it was (no registry ids)."""
    if request.param == "legacy":
        from application.knowledge import identifier_source

        monkeypatch.setattr(
            identifier_source,
            "registered_source",
            lambda _active, fresh, _source, _name, _registry, held: (fresh, held),
        )
    return request.param


def table_id(app, project_id: str) -> str:
    """The answer's table as the project's knowledge names it."""
    return Scoped(app)(project_id, TABLE)


@pytest.fixture
def asked(app, client, as_user, model, source_queries, identifier_format):
    """A project whose viewer, vera, kept to one table, asked a question answered from
    it; the owner asked it too."""
    alice, vera = as_user("alice"), as_user("vera")
    project_id = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    client.post(
        f"/projects/{project_id}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    scope(client, project_id, alice, [TABLE])
    knowledge = app.state.question_runner.snapshot(project_id)
    assert knowledge.identifier_format == identifier_format
    model.spec = Scoped(app)(project_id, COUNTED)
    source_queries.result = QueryResult(["건수"], [[FIGURE]], 0)
    question = ask(client, project_id, vera)
    assert question["status"] == "answered" and question["answer"]["sql"]
    assert FIGURE in json.dumps(question)
    owners = ask(client, project_id, alice)
    assert owners["status"] == "answered"
    return project_id, question, owners


def ask(client, project_id, headers):
    said = client.post(
        f"/projects/{project_id}/questions", json={"question": "결제 건수"}, headers=headers
    )
    assert said.status_code == 202, said.text
    return said.json()


def ask_answering_back(client, model, project_id, headers):
    """`ask`, where the answer reads words by its writer's own guess: those are asked back
    first (core.query.assumed_words), and the answer, the guess listed as its assumptions,
    is given once the person said what the words mean. The fake model records no reading
    of the reply, so its words are the meaning (terms.term_from_text); every other call is
    answered with its spec, as before."""
    answering = model.converse

    def converse(**request):
        tools = request.get("toolConfig", {}).get("tools", [])
        if any(t.get("toolSpec", {}).get("name") == "record_term" for t in tools):
            content = [{"text": ""}]
            return {"output": {"message": {"content": content}}, "usage": {"inputTokens": 1}}
        return answering(**request)

    model.converse = converse
    asked_back = ask(client, project_id, headers)
    assert asked_back["status"] == "needs_clarification", asked_back
    replied = client.post(
        f"/projects/{project_id}/questions/{asked_back['id']}/reply",
        json={"text": "결제한 사람입니다."},
        headers=headers,
    )
    assert replied.status_code == 202, replied.text
    question = replied.json()
    assert question["status"] == "answered", question
    assert question["answer"]["spec"]["assumed_terms"], question
    return question


def scope(client, project_id, owner, tables, denied=()):
    """vera kept to `tables` (physical names or the knowledge's ids), `denied` hidden."""
    named = Scoped(client.app)
    set_ = client.put(
        f"/projects/{project_id}/members/vera/scope",
        json={
            "tables": named(project_id, tables),
            "denied_columns": named(project_id, list(denied)),
        },
        headers=owner,
    )
    assert set_.status_code == 200, set_.text


def withheld(question, text="결제 건수"):
    """The question alone, said withheld: nothing of what its answer read."""
    body = json.dumps(question, ensure_ascii=False)
    assert question["withheld"] == "access.narrowed"
    assert question["question"] == text
    assert question["answer"] is None and question["ontop"] is None
    assert FIGURE not in body and "SELECT" not in body.upper() and TABLE not in body
    return True


def reads(client, project_id, question, headers):
    """Every read of a stored question a person makes: the question, and its
    conversation's history."""
    one = client.get(f"/projects/{project_id}/questions/{question['id']}", headers=headers)
    held = client.get(
        f"/projects/{project_id}/conversations/{question['conversation_id']}/questions",
        headers=headers,
    )
    assert one.status_code == held.status_code == 200
    [listed] = [q for q in held.json()["questions"] if q["id"] == question["id"]]
    return [one.json(), listed]


def test_within_the_scope_it_was_asked_in_the_answer_is_served_whole(client, as_user, asked):
    project_id, question, _ = asked
    for read in reads(client, project_id, question, as_user("vera")):
        assert read["withheld"] == "" and read["answer"]["rows"] == question["answer"]["rows"]


def test_a_viewer_narrowed_to_no_table_sees_no_rows_on_any_path(client, as_user, asked):
    project_id, question, owners = asked
    alice, vera = as_user("alice"), as_user("vera")
    scope(client, project_id, alice, [])

    assert all(withheld(read) for read in reads(client, project_id, question, vera))
    # What is asked of the answer itself is refused: it would read what it read.
    base = f"/projects/{project_id}/questions/{question['id']}"
    compared = client.post(f"{base}/compare", headers=vera)
    remembered = client.post(f"{base}/remember", json={"assumption": 0}, headers=vera)
    assert compared.status_code == remembered.status_code == 403
    # The owner reads all of the data: theirs is as it was.
    [one, listed] = reads(client, project_id, owners, alice)
    assert one["withheld"] == listed["withheld"] == ""
    assert FIGURE in json.dumps(one) and one["answer"]["sql"] == owners["answer"]["sql"]


def test_a_column_the_answer_read_denied_since_withholds_it(
    app, client, as_user, asked, model, source_queries
):
    """SQL the model wrote, reading a column by name: denied since, it is withheld; an
    answer that counts the table's rows (COUNT(*), no column) still is not."""
    project_id, counted, _ = asked
    vera = as_user("vera")
    plain = type(model).converse.__get__(model)
    answers = {
        "record_query": {"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"},
        "record_sql": {"answerable": True, "sql": f'SELECT guid AS "유저" FROM {TABLE}'},
    }

    def converse(**request):
        model.spec = answers[request["toolConfig"]["tools"][0]["toolSpec"]["name"]]
        return plain(**request)

    model.converse = converse
    named = ask(client, project_id, vera)
    assert named["answer"]["engine"] == "direct" and FIGURE in json.dumps(named)

    scope(client, project_id, as_user("alice"), [TABLE], denied=[f"{TABLE}.guid"])

    assert all(withheld(read) for read in reads(client, project_id, named, vera))
    for read in reads(client, project_id, counted, vera):
        assert read["withheld"] == "" and FIGURE in json.dumps(read)


def test_scope_given_back_shows_the_answer_again(client, as_user, asked):
    """Nothing was taken from the stored answer: only what is served."""
    project_id, question, _ = asked
    scope(client, project_id, as_user("alice"), [])
    scope(client, project_id, as_user("alice"), [TABLE])
    for read in reads(client, project_id, question, as_user("vera")):
        assert read["withheld"] == "" and FIGURE in json.dumps(read)


def test_a_follow_up_is_not_read_in_the_light_of_an_answer_withheld(
    app, client, as_user, asked, model
):
    """The turns a follow-up is read with are the ones its person may see now: an answer
    withheld says nothing to the model."""
    project_id, question, _ = asked
    vera = as_user("vera")
    other = next(
        t.id
        for t in app.state.question_runner.snapshot(project_id).tables
        if t.id != table_id(app, project_id)
    )

    def earlier_turns():
        model.calls.clear()
        client.post(
            f"/projects/{project_id}/questions",
            json={"question": "그럼 지난주는?", "conversation_id": question["conversation_id"]},
            headers=vera,
        )
        first = model.calls[0]["messages"]
        return [m["content"][0].get("text", "") for m in first[:-1]]

    assert "결제 건수" in earlier_turns()  # within the scope: read in its light
    scope(client, project_id, as_user("alice"), [other])
    assert "결제 건수" not in earlier_turns()


def test_an_answer_keeps_the_scope_it_was_made_within_and_never_serves_it(app, client, asked):
    """The runner stores the scope the asker had (AnsweredScope): vera's one table, the
    owner's every table. The question as served names neither."""
    project_id, question, owners = asked
    kept = app.state.questions.get(project_id, question["id"])
    assert kept.answered_within is not None
    assert kept.answered_within.tables == [table_id(app, project_id)]
    whole = app.state.questions.get(project_id, owners["id"])
    assert whole.answered_within is not None and whole.answered_within.tables is None
    assert "answered_within" not in json.dumps(question)


def test_a_greeting_a_narrowed_viewer_was_replied_is_shown_again(client, as_user, asked, model):
    """A greeting reads no data: the reply is within every scope, read again as it was
    said, not withheld."""
    project_id, _, _ = asked
    model.spec = {"answerable": False, "chat": "안녕하세요. 데이터에 대해 물어보세요."}
    vera = as_user("vera")
    said = client.post(
        f"/projects/{project_id}/questions", json={"question": "안녕하세요"}, headers=vera
    )
    assert said.status_code == 202 and said.json()["status"] == "chat"
    again = client.get(f"/projects/{project_id}/questions/{said.json()['id']}", headers=vera)
    assert again.json()["withheld"] == "" and again.json()["answer"]["message"]


def test_a_run_that_fails_is_held_to_the_scope_it_ran_within_not_one_narrowed_since(
    app, client, as_user, asked, monkeypatch
):
    """Asked with two tables, narrowed to one while it ran, failed naming the other's
    column: the error is what the wider scope read. The run keeps the scope it read once,
    as it keeps it answered, so the narrowed member is not shown the column (before, the
    error was held to the scope read again when it failed: the narrower, covering it)."""
    project_id, _, _ = asked
    alice, vera = as_user("alice"), as_user("vera")
    runner = app.state.question_runner
    other = next(
        t.id for t in runner.snapshot(project_id).tables if t.id != table_id(app, project_id)
    )
    scope(client, project_id, alice, [TABLE, other])
    hidden = f"{other}.price"

    def narrowed_then_failed(*_args, **_kwargs):
        scope(client, project_id, alice, [TABLE])
        raise RuntimeError(f"{hidden} 를 읽지 못했습니다")

    monkeypatch.setattr(runner, "ask", narrowed_then_failed)
    failed = ask(client, project_id, vera)
    assert failed["status"] == "failed"
    kept = app.state.questions.get(project_id, failed["id"])
    assert kept.answered_within is not None
    assert set(kept.answered_within.tables or []) == {table_id(app, project_id), other}
    again = client.get(f"/projects/{project_id}/questions/{failed['id']}", headers=vera)
    assert again.json()["withheld"] == "access.narrowed" and hidden not in again.text


@pytest.fixture
def wider(app, client, as_user, asked):
    """vera kept to two tables, the answer's and another (`hidden`: a column of the
    other), as a question of hers is answered; narrowed to the answer's table after."""
    project_id, _, _ = asked
    other = next(
        t
        for t in app.state.question_runner.snapshot(project_id).tables
        if t.id != table_id(app, project_id)
    )
    hidden = f"{other.id}.{other.columns[0].name}"
    scope(client, project_id, as_user("alice"), [TABLE, other.id])
    return project_id, other, hidden


def served_narrowed(client, as_user, project_id, question, hidden):
    """Each read of `question` by vera narrowed to the answer's table: its rows, and
    nothing that names `hidden`."""
    scope(client, project_id, as_user("alice"), [TABLE])
    served = reads(client, project_id, question, as_user("vera"))
    for read in served:
        body = json.dumps(read, ensure_ascii=False)
        assert read["withheld"] == "" and FIGURE in body
        assert hidden not in body
    return served


def test_a_word_taught_from_the_answer_in_the_wider_scope_is_not_served_narrowed(
    client, as_user, model, wider
):
    """vera confirmed how the answer read a word (an assumption naming the other table's
    column) while she could read it: the term taught (knowledge_added) names it, and was
    served after she was narrowed, beside the answer's rows."""
    project_id, other, hidden = wider
    vera = as_user("vera")
    column = hidden.rsplit(".", 1)[1]
    model.spec = Scoped(client.app)(project_id, COUNTED) | {
        "assumed_terms": [
            {
                "term": "회원",
                "meaning": f"{hidden}의 회원으로 읽었습니다.",
                "refers": [{"table": other.id, "column": column}],
            }
        ]
    }
    question = ask_answering_back(client, model, project_id, vera)
    remembered = client.post(
        f"/projects/{project_id}/questions/{question['id']}/remember",
        json={"assumption": 0},
        headers=vera,
    )
    assert remembered.status_code == 200
    assert hidden in remembered.json()["knowledge_added"]["meaning"]
    for read in served_narrowed(client, as_user, project_id, question, hidden):
        assert read["knowledge_added"] is None and read["remembered"] == []


def compared(app, monkeypatch, model, project_id, question, spec, sql=""):
    """`question` compared through the worker's own path: the model's SPARQL (`spec`),
    translated to `sql` and run on the answer's table ("": none translated)."""
    from datetime import UTC, datetime

    from application.questions.question_store import OntopRun
    from knoria_worker import analysis_worker

    runner, stored = app.state.question_runner, app.state.questions
    kept = stored.get(project_id, question["id"])
    running = OntopRun(status="running", started_at=datetime.now(UTC))
    stored.put(kept.model_copy(update={"ontop": running}))
    read: list[str] = []

    def query(table, sql, *_checked):
        read.append(table)
        return QueryResult(["n"], [[FIGURE]], 0)

    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    monkeypatch.setattr(runner, "translate", lambda *_: {"sql": sql} if sql else {"error": "-"})
    monkeypatch.setattr(runner, "later_runner", lambda *_: lambda _: query)
    model.spec = spec
    done = analysis_worker._compare({"project_id": project_id, "question_id": question["id"]})
    assert all(t == table_id(app, project_id) for t in read)
    return done["status"]


def test_what_the_comparison_said_in_the_wider_scope_is_not_served_narrowed(
    app, client, as_user, model, monkeypatch, wider
):
    """The comparison, asked while vera could read both tables, found no answer and said
    why naming the other's column: its message was served with the answer's rows after
    she was narrowed."""
    project_id, _, hidden = wider
    question = ask(client, project_id, as_user("vera"))
    said = {"answerable": False, "reason": f"{hidden}의 뜻을 확인해야 합니다.", "sparql": ""}
    assert compared(app, monkeypatch, model, project_id, question, said) == "not_answerable"
    assert hidden in app.state.questions.get(project_id, question["id"]).ontop.message
    for read in served_narrowed(client, as_user, project_id, question, hidden):
        assert read["ontop"]["status"] == "not_answerable" and read["ontop"]["message"] == ""


def test_the_comparisons_sparql_is_not_served_narrowed(
    app, client, as_user, model, monkeypatch, wider
):
    """The comparison's SQL read the answer's table alone, and its SPARQL named the other
    table's column (a prefix): checked by no read, it was served after vera was narrowed.
    Its SQL and rows, which the scope check read, are."""
    project_id, _, hidden = wider
    question = ask(client, project_id, as_user("vera"))
    sparql = (
        f"PREFIX hidden: <urn:{hidden}>\nSELECT (COUNT(?r) AS ?n) WHERE {{ ?r a <urn:counted> }}"
    )
    said = {"answerable": True, "reason": "", "sparql": sparql}
    sql = f"SELECT COUNT(*) AS n FROM {TABLE}"
    assert compared(app, monkeypatch, model, project_id, question, said, sql) == "answered"
    assert app.state.questions.get(project_id, question["id"]).ontop.sparql == sparql
    for read in served_narrowed(client, as_user, project_id, question, hidden):
        assert read["ontop"]["sparql"] == "" and read["ontop"]["rows"] == [[FIGURE]]


def test_a_clarification_asked_in_the_wider_scope_is_not_there_to_reply_to_narrowed(
    app, client, as_user, model, wider
):
    """vera was asked back with options naming the other table's column, and narrowed:
    the clarification is withheld from her, and a reply by its index (or in words) is
    refused as one to a question that is not there, so nothing is learned from the option
    she cannot see (before, its meaning became the answer's applied_answer, served)."""
    project_id, other, hidden = wider
    vera = as_user("vera")
    model.spec = {
        "answerable": False,
        "clarify": {
            "term": "회원",
            "question": "'회원'은 누구인가요?",
            "options": [
                {
                    "label": "숨은 회원",
                    "meaning": f"{hidden}이 있는 회원이다.",
                    "refers": [{"table": other.id}],
                },
                {
                    "label": "결제한 사람",
                    "meaning": "결제한 사람이다.",
                    "refers": [{"table": table_id(app, project_id)}],
                },
            ],
        },
    }
    asked_back = ask(client, project_id, vera)
    assert asked_back["status"] == "needs_clarification"
    scope(client, project_id, as_user("alice"), [TABLE])
    missing = client.post(
        f"/projects/{project_id}/questions/question-none/reply", json={"option": 0}, headers=vera
    )
    for body in ({"option": 0}, {"option": 9}, {"text": "숨은 회원"}):
        replied = client.post(
            f"/projects/{project_id}/questions/{asked_back['id']}/reply", json=body, headers=vera
        )
        assert (replied.status_code, replied.json()) == (missing.status_code, missing.json())
        assert replied.status_code == 404
    kept = app.state.questions.in_conversation(project_id, asked_back["conversation_id"])
    # Asked again with nothing: no question answered with the option, no applied_answer.
    assert [q.id for q in kept] == [asked_back["id"]] and kept[0].status == "needs_clarification"


def test_an_assumption_not_served_narrowed_is_not_there_to_confirm(client, as_user, model, wider):
    """The answer read two words as the other table's column, and vera was narrowed: the
    assumptions are not served to her, and confirming one by its index is refused as an
    index beyond them is (the same 422: how many there were is not said), nothing taught
    (before, the stored assumption became a term for review naming the column)."""
    project_id, other, hidden = wider
    vera, alice = as_user("vera"), as_user("alice")
    column = hidden.rsplit(".", 1)[1]
    model.spec = Scoped(client.app)(project_id, COUNTED) | {
        "assumed_terms": [
            {
                "term": term,
                "meaning": f"{hidden}의 {term}으로 읽었습니다.",
                "refers": [{"table": other.id, "column": column}],
            }
            for term in ("회원", "고객")
        ]
    }
    question = ask_answering_back(client, model, project_id, vera)
    served_narrowed(client, as_user, project_id, question, hidden)
    base = f"/projects/{project_id}/questions/{question['id']}/remember"
    beyond = client.post(base, json={"assumption": 9}, headers=vera)
    assert beyond.status_code == 422
    for index in (0, 1):
        confirmed = client.post(base, json={"assumption": index}, headers=vera)
        assert (confirmed.status_code, confirmed.json()) == (422, beyond.json())
    pending = client.get(f"/projects/{project_id}/knowledge/changes", headers=alice)
    assert pending.json()["changes"] == []


def test_a_comparison_is_held_to_the_scope_it_was_asked_within_not_the_answers(
    app, client, as_user, model, monkeypatch, asked
):
    """The answer was made within vera's one table; her scope was widened, the comparison
    asked then said why naming the other table's column, and she was narrowed back: the
    answer is made within her scope, the comparison is not, and what it said is not
    served (before, it was held to the answer's scope alone, covered)."""
    project_id, question, _ = asked
    other = next(
        t
        for t in app.state.question_runner.snapshot(project_id).tables
        if t.id != table_id(app, project_id)
    )
    hidden = f"{other.id}.{other.columns[0].name}"
    scope(client, project_id, as_user("alice"), [TABLE, other.id])
    said = {"answerable": False, "reason": f"{hidden}의 뜻을 확인해야 합니다.", "sparql": ""}
    assert compared(app, monkeypatch, model, project_id, question, said) == "not_answerable"
    kept = app.state.questions.get(project_id, question["id"]).ontop
    assert kept.compared_within is not None
    assert set(kept.compared_within.tables or []) == {table_id(app, project_id), other.id}
    for read in served_narrowed(client, as_user, project_id, question, hidden):
        assert read["ontop"]["status"] == "not_answerable" and read["ontop"]["message"] == ""
        assert "compared_within" not in read["ontop"]
    # Widened again, it is within her scope: said as it was.
    scope(client, project_id, as_user("alice"), [TABLE, other.id])
    again = client.get(
        f"/projects/{project_id}/questions/{question['id']}", headers=as_user("vera")
    )
    assert hidden in again.json()["ontop"]["message"]
