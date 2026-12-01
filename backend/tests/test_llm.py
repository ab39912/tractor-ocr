"""Parsing the model's streamed reply."""
import llm


def test_sse_parsing_skips_noise_and_stops_at_done():
    lines = [b": keep-alive", b"data: {\"a\": 1}", b"", "data: not json", b"data: {\"a\": 2}",
             b"data: [DONE]", b"data: {\"a\": 3}"]
    assert list(llm.iter_sse_data(lines)) == [{"a": 1}, {"a": 2}]


def test_provider_is_none_without_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert llm.provider() == "none"
