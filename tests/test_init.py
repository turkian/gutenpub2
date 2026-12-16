"""init: how the LLM loop's outcome becomes book.yaml, and who picks the cover."""

from __future__ import annotations

import shutil

from conftest import MINI
from gutenpub import init
from gutenpub.config import Cover
from gutenpub.gates import run_gates
from gutenpub.llm import ScriptedClient, Usage
from gutenpub.loop import LoopOutcome


def test_created_client_also_picks_the_cover(tmp_path, monkeypatch):
    """With no client given, init creates one and uses that same client for the cover search."""
    created = ScriptedClient({})
    seen = {}

    def fake_loop(book_dir, source, analysis, draft, *, client, epubcheck, max_iterations):
        seen["loop"] = client
        gates = run_gates(draft, source, analysis=analysis, epubcheck=False)
        return LoopOutcome(draft, gates, 1, "clean", [], Usage(calls=1))

    def fake_cover(config, book_dir, *, client=None, http=None):
        seen["cover"] = client
        return Cover(), ["text cover"]

    monkeypatch.setattr(init, "AnthropicClient", lambda model=None: created)
    monkeypatch.setattr(init, "run_loop", fake_loop)
    monkeypatch.setattr(init, "find_cover", fake_cover)
    shutil.copyfile(MINI / "gods-mini.txt", tmp_path / "gods.txt")

    result = init.init_book(tmp_path / "gods.txt", tmp_path / "books", use_llm=True, epubcheck=False)

    assert seen == {"loop": created, "cover": created}
    assert result.llm_used


def _outcome(stop_reason: str, calls: int, remaining: list[str]) -> LoopOutcome:
    return LoopOutcome(
        config=None,  # type: ignore[arg-type]  # _from_loop only passes it on
        gates=None,  # type: ignore[arg-type]
        iterations=1,
        stop_reason=stop_reason,
        remaining=remaining,
        usage=Usage(calls=calls),
        unanswered=["a hint"],
    )


def test_failed_loop_without_any_answer_is_heuristic_only():
    refined = init._from_loop(_outcome("llm_error", 0, ["llm_error: plan: cannot reach the API"]))
    assert not refined.llm_used
    assert refined.warnings == [
        "LLM loop failed, see the review notes: llm_error: plan: cannot reach the API"
    ]
    assert refined.remaining[-1] == "hint the review did not answer: a hint"


def test_failed_loop_after_some_answers_still_counts_as_llm():
    refined = init._from_loop(_outcome("llm_error", 2, []))
    assert refined.llm_used
    assert refined.warnings == ["LLM loop failed, see the review notes: unknown error"]
