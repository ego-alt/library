"""Ask: what a selection means, or the reader's question about it. The model
is faked (llm_caller.complete), so these tests never make a real network call."""

from types import SimpleNamespace

import llm_caller
import pytest
from llm_caller import LLMError


@pytest.fixture
def sent(monkeypatch):
    """What /ask sends to the model; it answers "a definition"."""
    calls = []

    def complete(**kw):
        calls.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="…"), SimpleNamespace(type="text", text="a definition")])

    monkeypatch.setattr(llm_caller, "complete", complete)
    return calls


def test_ask_answers_with_the_models_text(standard_client, sent):
    r = standard_client.post("/ask", json={"text": " ephemeral ", "context": "a joy, ephemeral as snow"})
    assert r.status_code == 200 and r.get_json() == {"answer": "a definition"}
    content = sent[0]["messages"][0]["content"]
    assert content == "Selection: ephemeral\nParagraph: a joy, ephemeral as snow"


def test_a_question_carries_the_exchange_so_far(standard_client, sent):
    history = [{"question": "", "answer": "A sailing ship."}, {"question": "how big?", "answer": "Three masts."}]
    standard_client.post("/ask", json={"text": "barque", "context": "the barque sailed", "question": " where from? ", "history": history})
    assert sent[0]["messages"] == [
        {"role": "user", "content": "Selection: barque\nParagraph: the barque sailed"},
        {"role": "assistant", "content": "A sailing ship."},
        {"role": "user", "content": "Question: how big?"},
        {"role": "assistant", "content": "Three masts."},
        {"role": "user", "content": "Question: where from?"},
    ]


def test_ask_leaves_out_what_the_page_got_wrong_and_keeps_the_selection_first(standard_client, sent):
    history = ["junk", {"question": "q?", "answer": ""}, {"question": "", "answer": "no question, not first"}]
    history += [{"question": f"q{n}", "answer": f"a{n}"} for n in range(12)]
    standard_client.post("/ask", json={"text": "barque", "context": "c", "question": "last?", "history": history})
    messages = sent[0]["messages"]
    assert len(messages) == 2 * 8 + 1, "the last 8 exchanges, then the question"
    assert messages[0]["content"] == "Selection: barque\nParagraph: c\n\nQuestion: q4"
    assert messages[-1] == {"role": "user", "content": "Question: last?"}


def test_ask_prompt_covers_all_three_cases(standard_client, sent):
    standard_client.post("/ask", json={"text": "Weltschmerz", "context": "a mood of Weltschmerz"})
    for phrase in ("not in English", "single word", "longer English passage"):
        assert phrase in sent[0]["system"]


def test_ask_returns_502_when_the_model_fails(standard_client, monkeypatch):
    def boom(**kw):
        raise LLMError("provider down")

    monkeypatch.setattr(llm_caller, "complete", boom)
    r = standard_client.post("/ask", json={"text": "x", "context": "foo", "question": "why?"})
    assert r.status_code == 502
    # Provider details go to the log, not to the reader.
    assert r.get_json()["error"] == "Couldn't get an answer just now."


def test_ask_reaches_a_server_that_isnt_there_as_a_502(standard_client, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9")   # nothing listens there
    assert standard_client.post("/ask", json={"text": "x", "context": "y"}).status_code == 502


@pytest.mark.parametrize("unset", ["LLM_API_KEY", "LLM_MODEL"])
def test_ask_reports_not_being_set_up_plainly(standard_client, monkeypatch, unset):
    monkeypatch.delenv(unset)
    monkeypatch.setattr(llm_caller, "complete", lambda **kw: pytest.fail("not set up: no call"))
    r = standard_client.post("/ask", json={"text": "x", "context": "y"})
    assert r.status_code == 503
    assert r.get_json()["error"] == "AI help isn't set up on this library."


def test_ask_requires_text(standard_client):
    assert standard_client.post("/ask", json={"text": " "}).status_code == 400


def test_ask_requires_sign_in(client):
    r = client.post("/ask", json={"text": "t", "context": "c", "question": "q"})
    assert r.status_code == 401
    assert r.get_json()["error"] == "Sign in to do that."


def test_the_old_routes_are_gone(standard_client):
    assert standard_client.post("/ask_question", json={"context": "c", "question": "q"}).status_code == 404
    assert standard_client.post("/explain", json={"text": "t", "context": "c"}).status_code == 404
