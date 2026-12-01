"""Choosing the manual, refusing when unsure, and the no-LLM fallback."""
import pytest

import config


@pytest.mark.parametrize("question, expected", [
    ("How do I engage 4WD on my 2638?", "2638"),
    ("tire pressure for the 2645", "2645"),
    ("oil capacity of the 6065", "6000-series"),
    ("my 5155 won't start", "5100-series"),
    ("emax 20s charge lamp", "emax-20s"),
])
def test_model_named_in_question_is_detected(bot, question, expected):
    assert bot.detect_manual(question) == expected


def test_model_in_question_beats_the_picker(bot):
    assert bot.resolve_manual("how much oil does the 2645 take", "2638", []) == "2645"


def test_model_carries_over_from_earlier_turns(bot):
    history = [{"role": "user", "content": "I have a 2638"}, {"role": "assistant", "content": "OK"}]
    assert bot.resolve_manual("how do I engage the PTO", None, history) == "2638"


def test_no_model_means_ask_which_tractor(bot):
    prep = bot.prepare("how do I change the oil?")
    assert prep["mode"] == "clarify" and prep["needs_model"] is True


def test_unknown_question_is_not_answered(bot):
    prep = bot.prepare("qwzx vbnm plkj", manual_id="2645")
    assert prep["mode"] == "not_found"


def test_answer_mode_sends_excerpts_with_page_markers(bot):
    prep = bot.prepare("How do I check the battery?", manual_id="2645")
    assert prep["mode"] == "answer"
    user_msg = prep["messages"][-1]["content"]
    assert "<excerpt" in user_msg and "Customer question: How do I check the battery?" in user_msg
    assert "2645" in prep["system"] or config.manual_by_id("2645")["label"] in prep["system"]


def test_history_is_trimmed_to_alternating_turns(bot):
    history = [{"role": "assistant", "content": "hello"},           # dropped: must start with user
               {"role": "user", "content": "a"}, {"role": "user", "content": "b"},  # merged
               {"role": "assistant", "content": "c"}]
    msgs = bot._llm_messages("q", [{"pages": [1], "heading": "H", "text": "t"}], "M", history)
    roles = [m["role"] for m in msgs]
    assert roles == ["user", "assistant", "user"]
    assert msgs[0]["content"] == "a\nb"


def test_without_llm_key_answers_are_extractive_with_citations(bot):
    out = bot.answer("How do I check the battery?", manual_id="2645")
    assert out["mode"] == "none"
    assert "[p. " in out["answer"] and out["sources"]


def test_llm_failure_falls_back_to_manual_lines(bot, monkeypatch):
    import llm

    def boom(*a, **k):
        raise llm.LLMError("timeout: simulated")
    monkeypatch.setattr(llm, "provider", lambda: "openai")
    monkeypatch.setattr(llm, "chat", boom)
    out = bot.answer("How do I check the battery?", manual_id="2645")
    assert out["answer"].startswith("The answer writer isn't available")
    assert "[p. " in out["answer"]
