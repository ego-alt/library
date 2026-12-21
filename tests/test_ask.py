"""Ask: the reader's question about a selection, answered as it's written.
The model is faked (llm_caller.stream), so these tests make no real call."""

import json

import llm_caller
import pytest
from llm_caller import LLMError

from library.routes import reader


@pytest.fixture
def sent(monkeypatch):
    """What /ask sends to the model, which writes "a definition" in two pieces."""
    calls = []

    def stream(**kw):
        calls.append(kw)
        yield from ("a ", "definition")

    monkeypatch.setattr(llm_caller, "stream", stream)
    return calls


def events(response):
    assert response.mimetype == "text/event-stream"
    return [json.loads(line.removeprefix("data: ")) for line in response.get_data(as_text=True).split("\n\n") if line]


def test_ask_streams_the_models_answer(standard_client, sent):
    r = standard_client.post("/ask", json={"text": " ephemeral ", "context": "a joy, ephemeral as snow", "question": " what does it mean? "})
    assert r.status_code == 200 and events(r) == [{"text": "a "}, {"text": "definition"}, {"done": True}]
    assert r.headers["X-Accel-Buffering"] == "no", "nginx passes the pieces on as they come"
    assert sent[0]["messages"] == [{"role": "user", "content": "Selection: ephemeral\nParagraph: a joy, ephemeral as snow\n\nQuestion: what does it mean?"}]
    assert sent[0]["timeout"] == reader.ASK_TIMEOUT and "temperature" not in sent[0]


def test_a_question_carries_the_exchange_so_far(standard_client, sent):
    history = [{"question": "what is it?", "answer": "A sailing ship."}, {"question": "how big?", "answer": "Three masts."}]
    standard_client.post("/ask", json={"text": "barque", "context": "the barque sailed", "question": " where from? ", "history": history}).get_data()
    assert sent[0]["messages"] == [
        {"role": "user", "content": "Selection: barque\nParagraph: the barque sailed\n\nQuestion: what is it?"},
        {"role": "assistant", "content": "A sailing ship."},
        {"role": "user", "content": "Question: how big?"},
        {"role": "assistant", "content": "Three masts."},
        {"role": "user", "content": "Question: where from?"},
    ]


def test_ask_leaves_out_what_the_page_got_wrong_and_keeps_the_selection_first(standard_client, sent):
    history = ["junk", {"question": "q?", "answer": ""}, {"question": "", "answer": "no question"}]
    history += [{"question": f"q{n}", "answer": f"a{n}"} for n in range(12)]
    standard_client.post("/ask", json={"text": "barque", "context": "c", "question": "last?", "history": history}).get_data()
    messages = sent[0]["messages"]
    assert len(messages) == 2 * reader.ASK_HISTORY + 1, "the last 8 exchanges, then the question"
    assert messages[0]["content"] == "Selection: barque\nParagraph: c\n\nQuestion: q4"
    assert messages[-1] == {"role": "user", "content": "Question: last?"}


def test_ask_waits_for_a_question(standard_client, sent):
    r = standard_client.post("/ask", json={"text": "Weltschmerz", "context": "a mood of Weltschmerz", "question": " "})
    assert r.status_code == 400 and r.get_json()["error"] == "Type a question."
    assert sent == [], "nothing is asked on the reader's behalf"


def test_a_model_that_fails_before_its_first_words_is_a_502(standard_client, monkeypatch):
    def stream(**kw):
        raise LLMError("provider down")
        yield

    monkeypatch.setattr(llm_caller, "stream", stream)
    r = standard_client.post("/ask", json={"text": "x", "context": "foo", "question": "why?"})
    assert r.status_code == 502
    # Provider details go to the log, not to the reader.
    assert r.get_json()["error"] == "Couldn't get an answer just now."


def test_an_answer_that_stops_part_way_says_so(standard_client, monkeypatch):
    def stream(**kw):
        yield "Half an "
        raise LLMError("timed out")

    monkeypatch.setattr(llm_caller, "stream", stream)
    r = standard_client.post("/ask", json={"text": "x", "context": "y", "question": "why?"})
    assert events(r) == [{"text": "Half an "}, {"error": "The answer stopped part way."}]


def test_ask_reaches_a_server_that_isnt_there_as_a_502(standard_client):
    assert standard_client.post("/ask", json={"text": "x", "context": "y", "question": "why?"}).status_code == 502   # conftest's address


@pytest.mark.parametrize("unset", ["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"])
def test_ask_reports_not_being_set_up_plainly(standard_client, monkeypatch, unset):
    monkeypatch.delenv(unset)
    monkeypatch.setattr(llm_caller, "stream", lambda **kw: pytest.fail("not set up: no call"))
    r = standard_client.post("/ask", json={"text": "x", "context": "y", "question": "why?"})
    assert r.status_code == 503
    assert r.get_json()["error"] == "AI help isn't set up on this library."


def test_the_reader_offers_ask_only_when_its_set_up(standard_client, book, monkeypatch):
    assert "window.ASK = true;" in standard_client.get(f"/read/{book.filename}").get_data(as_text=True)
    monkeypatch.delenv("LLM_MODEL")
    assert "window.ASK = false;" in standard_client.get(f"/read/{book.filename}").get_data(as_text=True)


def test_ask_requires_text(standard_client):
    assert standard_client.post("/ask", json={"text": " "}).status_code == 400


def test_ask_requires_sign_in(client):
    r = client.post("/ask", json={"text": "t", "context": "c", "question": "q"})
    assert r.status_code == 401
    assert r.get_json()["error"] == "Sign in to do that."


def test_the_old_routes_are_gone(standard_client):
    assert standard_client.post("/ask_question", json={"context": "c", "question": "q"}).status_code == 404
    assert standard_client.post("/explain", json={"text": "t", "context": "c"}).status_code == 404
