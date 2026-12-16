"""Claude client: answers that are not objects, and settings that are not valid."""

from __future__ import annotations

import pytest

from gutenpub import llm


def test_answer_must_be_a_json_object():
    assert llm._parse_answer("plan", '{"notes": []}') == {"notes": []}
    with pytest.raises(llm.LLMError, match="plan: the answer is not a JSON object"):
        llm._parse_answer("plan", "[1, 2]")
    with pytest.raises(llm.LLMError, match="plan: the answer is not valid JSON"):
        llm._parse_answer("plan", "not json")


def test_invalid_effort_is_refused_before_any_request(monkeypatch):
    """A typo in GUTENPUB_EFFORT fails with a clear message, not an API error."""
    client = llm.AnthropicClient.__new__(llm.AnthropicClient)  # skip __init__: no SDK client, no network
    client.model, client.effort = "any", "extreme"
    with pytest.raises(llm.LLMError, match="effort 'extreme' is not one of"):
        client.ask("plan", "system", "prompt", {})


def test_usage_tolerates_missing_cache_fields():
    class Bare:
        input_tokens, output_tokens = 10, None

    assert llm._usage(Bare()) == llm.Usage(calls=1, input_tokens=10)
