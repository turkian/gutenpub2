"""The LLM refinement loop with a scripted client (spec: book-init)."""

from __future__ import annotations

import json
import shutil

import pytest
import yaml

from conftest import FRENCH, MAGAZINE, MINI, STORY
from gutenpub.analyse import analyse, draft_config
from gutenpub.cleanup import clean_book
from gutenpub.config import dump_config, parse_config
from gutenpub.excerpts import review_excerpts
from gutenpub.init import init_book
from gutenpub.llm import ScriptedClient, Usage, render, system_prompt
from gutenpub.loop import run_loop
from gutenpub.source import Source


@pytest.fixture
def book(tmp_path):
    """books/verne-mini/ with its heuristic draft."""
    book_dir = tmp_path / "books" / "verne-mini"
    book_dir.mkdir(parents=True)
    shutil.copyfile(MINI / "verne-mini.txt", book_dir / "book.txt")
    source = Source.read(book_dir / "book.txt")
    analysis = analyse(source)
    return book_dir, source, analysis, draft_config(analysis)


def as_answer(config, notes=("ok",)):
    return {"book_yaml": dump_config(config), "notes": list(notes)}


def without_drops(config):
    data = config.to_yaml_data()
    data["drop"] = []
    return parse_config(data)


NO_ISSUES = {"issues": []}
NOTES_KEPT = {
    "issues": [
        {
            "line": 42,
            "problem": "The editor's notes are left in the book.",
            "fix": "Drop lines 30-46 as production credits.",
        }
    ]
}


def run(book, client, **kwargs):
    book_dir, source, analysis, draft = book
    return run_loop(book_dir, source, analysis, draft, client=client, epubcheck=False, **kwargs)


# --------------------------------------------------------------------------- 7.1 client and prompts


def test_prompts_render_and_usage_recorded(book):
    _, _, _analysis, draft = book
    client = ScriptedClient({"plan": [as_answer(draft)], "review": [NO_ISSUES]})
    outcome = run(book, client)
    steps = [step for step, _ in client.prompts]
    assert steps == ["plan", "review"]
    plan_prompt = client.prompts[0][1]
    assert "{{" not in plan_prompt and '"chapters_found": 2' in plan_prompt
    assert "    58| I" in plan_prompt
    assert outcome.usage.calls == 2 and outcome.usage.input_tokens > 0
    assert "JSON Schema of book.yaml" in system_prompt() and '"BookConfig"' in system_prompt()
    assert "{{" not in render("patch", issues="x", config="y", excerpts="z")


# --------------------------------------------------------------------------- 7.3 the loop


def test_converged(book):
    outcome = run(book, ScriptedClient({"plan": [as_answer(book[3])], "review": [NO_ISSUES]}))
    assert (outcome.iterations, outcome.stop_reason, outcome.remaining) == (1, "converged", [])


def test_issue_fixed_in_a_later_iteration(book):
    book_dir, _, _, draft = book
    client = ScriptedClient(
        {
            "plan": [as_answer(without_drops(draft))],
            "review": [NOTES_KEPT, NO_ISSUES],
            "patch": [as_answer(draft, ["drop lines 30-46: production credits"])],
        }
    )
    outcome = run(book, client)
    assert (outcome.iterations, outcome.stop_reason) == (2, "converged")
    assert any(d.reason == "production credits and transcriber's notes" for d in outcome.config.drop)
    first = yaml.safe_load((book_dir / ".init" / "iter-01" / "book.yaml").read_text())
    assert first.get("drop") is None
    patch_prompt = next(p for step, p in client.prompts if step == "patch")
    assert "editor's notes are left" in patch_prompt and "    42| " in patch_prompt


def test_invalid_patch_keeps_last_valid_config(book):
    book_dir, _, _, draft = book
    broken = {"book_yaml": "structure:\n  chapters: not-a-list\n", "notes": ["oops"]}
    client = ScriptedClient(
        {
            "plan": [as_answer(without_drops(draft))],
            "review": [NOTES_KEPT, NOTES_KEPT, NO_ISSUES],
            "patch": [broken, as_answer(draft)],
        }
    )
    outcome = run(book, client)
    assert outcome.stop_reason == "converged" and outcome.iterations == 3
    second = book_dir / ".init" / "iter-02"
    issues = json.loads((second / "issues.json").read_text())
    assert any(i["code"] == "invalid_patch" and "was rejected" in i["message"] for i in issues)
    assert (second / "book.yaml").read_text() == (book_dir / ".init" / "iter-01" / "book.yaml").read_text()
    third_patch_prompt = [p for step, p in client.prompts if step == "patch"][1]
    assert "invalid_patch" in third_patch_prompt


def test_review_skipped_when_gates_fail(book):
    _, _, _, draft = book
    data = draft.to_yaml_data()
    data["structure"]["chapters"][1]["line"] = 57  # a blank line: the config check fails
    invalid = parse_config(data)
    client = ScriptedClient({"plan": [as_answer(draft)], "review": [NO_ISSUES]})
    book_dir, source, analysis, _ = book
    outcome = run_loop(book_dir, source, analysis, invalid, client=client, epubcheck=False)
    assert outcome.stop_reason == "converged"  # the valid plan replaced the invalid draft


# --------------------------------------------------------------------------- 7.4 stopping and history


def test_no_progress(book):
    _, _, _, draft = book
    client = ScriptedClient({"plan": [as_answer(draft)], "review": [NOTES_KEPT], "patch": [as_answer(draft)]})
    outcome = run(book, client)
    assert (outcome.iterations, outcome.stop_reason) == (2, "no_progress")
    assert any("editor's notes are left" in r for r in outcome.remaining)


def test_max_iterations(book):
    _, _, _, draft = book
    reviews = [{"issues": [{"line": 60 + i, "problem": f"problem {i}", "fix": "x"}]} for i in range(5)]
    client = ScriptedClient({"plan": [as_answer(draft)], "review": reviews, "patch": [as_answer(draft)]})
    outcome = run(book, client, max_iterations=3)
    assert (outcome.iterations, outcome.stop_reason) == (3, "max_iterations")


def test_inspect_a_run(book):
    book_dir, _, _, draft = book
    client = ScriptedClient(
        {
            "plan": [as_answer(without_drops(draft))],
            "review": [
                NOTES_KEPT,
                {"issues": [{"line": 51, "problem": "author line kept", "fix": "drop 51"}]},
                NO_ISSUES,
            ],
            "patch": [as_answer(without_drops(draft)), as_answer(draft)],
        }
    )
    outcome = run(book, client)
    folders = sorted(p.name for p in (book_dir / ".init").iterdir() if p.is_dir())
    assert folders == ["iter-01", "iter-02", "iter-03"]
    for folder in folders:
        for name in ("book.yaml", "gates.json", "issues.json", "usage.json"):
            assert (book_dir / ".init" / folder / name).exists()
    summary = yaml.safe_load((book_dir / ".init" / "summary.yaml").read_text())
    assert summary["iterations"] == 3 and summary["stop_reason"] == "converged"
    assert summary["usage"]["calls"] == outcome.usage.calls == 6
    assert any(line.startswith("tokens: ") for line in outcome.summary)
    # Each round counts the call that wrote its book.yaml (plan, then patch) and its review,
    # so the rounds add up to the run's total.
    rounds = [json.loads((book_dir / ".init" / f / "usage.json").read_text()) for f in folders]
    assert [r["calls"] for r in rounds] == [2, 2, 2]
    for name, total in summary["usage"].items():
        assert sum(r[name] for r in rounds) == total


def test_remaining_issues_in_book_yaml_header(tmp_path):
    source = Source.read(STORY)
    draft = draft_config(analyse(source))
    stuck = {
        "issues": [{"line": 40, "problem": "the editor's teaser is not the author's text", "fix": "drop"}]
    }
    client = ScriptedClient({"plan": [as_answer(draft)], "review": [stuck], "patch": [as_answer(draft)]})
    result = init_book(STORY, tmp_path, client=client, epubcheck=False)
    header = (result.book_dir / "book.yaml").read_text().split("source:")[0]
    assert "(heuristics + LLM loop)" in header and "stopped: no progress" in header
    assert "the editor's teaser is not the author's text" in header


# --------------------------------------------------------------------------- 7.2 excerpts


def long_french_book(tmp_path, entries_per_chapter=600):
    """The French novel made long: the keeper's log, one numbered paragraph per night, at the end of
    every chapter. Each line is unique, so a line of the middle can only be in the excerpts if sent."""
    lines = FRENCH.read_text(encoding="utf-8").split("\n")
    ends = {"II", "III", "IV", "V", "VI", "FIN"}  # the line after each chapter
    out: list[str] = []
    night = 0
    for line in lines:
        if line in ends:
            for _ in range(entries_per_chapter):
                night += 1
                out += [
                    f"Nuit {night}: mer grosse, vent d'ouest, brume au large du rocher",
                    f"des Brumes; feu {night} allumé au crépuscule et éteint à l'aube.",
                    "",
                ]
        out.append(line)
    path = tmp_path / "long.txt"
    path.write_text("\n".join(out), encoding="utf-8")
    return path


def test_review_input_bounded(tmp_path):
    source = Source.read(long_french_book(tmp_path))
    analysis = analyse(source)
    config = draft_config(analysis)
    content = clean_book(config, source)
    text = review_excerpts(config, content, source, analysis)
    assert source.line_count > 10_000
    assert len(text) <= 41_000 < len(source.text) / 10
    first = analysis.chapters[0].line
    assert f"{first:>6}| I" in text and "-> heading: I [chapter]" in text
    assert "-> removed: production credits and transcriber's notes" in text
    middle = source.line(5000).strip()
    assert middle and middle not in text  # the bulk of the book is not sent


def test_usage_add():
    total = Usage()
    total.add(Usage(calls=1, input_tokens=10, output_tokens=2))
    total.add(Usage(calls=1, input_tokens=5, cache_read_tokens=100))
    assert (total.calls, total.input_tokens, total.cache_read_tokens) == (2, 15, 100)


class FailingClient:
    """Every call fails, as with an exhausted credit balance or a bad key."""

    model = "failing"

    def __init__(self, fail_on=("plan", "review", "patch"), answers=None):
        self.fail_on, self.calls = fail_on, []
        self.scripted = ScriptedClient(answers or {})

    def ask(self, step, system, prompt, schema, images=None):
        from gutenpub.llm import LLMError

        self.calls.append(step)
        if step in self.fail_on:
            raise LLMError(f"{step}: API error 400: Your credit balance is too low")
        return self.scripted.ask(step, system, prompt, schema)


def test_llm_failure_is_not_convergence(book):
    client = FailingClient()
    outcome = run(book, client)
    assert outcome.stop_reason == "llm_error" and outcome.iterations == 1
    assert client.calls == ["plan"]  # no review is attempted once the plan call failed
    assert any("credit balance is too low" in r for r in outcome.remaining)
    assert outcome.config == book[3]  # the heuristic draft is kept


def test_review_failure_is_not_convergence(book):
    client = FailingClient(fail_on=("review",), answers={"plan": [as_answer(book[3])]})
    outcome = run(book, client)
    assert outcome.stop_reason == "llm_error" and client.calls == ["plan", "review"]
    assert any("review: API error" in r for r in outcome.remaining)


def test_init_reports_llm_failure(tmp_path):
    result = init_book(STORY, tmp_path, client=FailingClient(), epubcheck=False)
    assert not result.llm_used
    assert any("LLM loop failed" in w and "credit balance" in w for w in result.warnings)
    header = (result.book_dir / "book.yaml").read_text().split("source:")[0]
    assert "(heuristics only)" in header and "stopped: llm error" in header


# --------------------------------------------------------------------------- verdict at the end of a run


def test_verdict_ready(tmp_path):
    source = Source.read(STORY)
    analysis = analyse(source)
    draft = draft_config(analysis)
    from gutenpub.gates import run_gates

    hints = run_gates(draft, source, analysis=analysis, epubcheck=False).hints
    assert hints  # the story's quoted passages are indented
    answers = [
        {"about": h.split(" are ")[0], "decision": "accepted", "reason": "a quotation, fine as text"}
        for h in hints
    ]
    client = ScriptedClient({"plan": [as_answer(draft)], "review": [{"issues": [], "answers": answers}]})
    result = init_book(STORY, tmp_path, client=client, epubcheck=False, cover=False)
    assert result.verdict.startswith("READY")
    assert "Status: READY" in (result.book_dir / "book.yaml").read_text().split("source:")[0]


def test_verdict_review_needed(tmp_path):
    source = Source.read(STORY)
    draft = draft_config(analyse(source))
    stuck = {
        "issues": [{"line": 40, "problem": "the editor's teaser is not the author's text", "fix": "drop"}]
    }
    client = ScriptedClient({"plan": [as_answer(draft)], "review": [stuck], "patch": [as_answer(draft)]})
    result = init_book(STORY, tmp_path, client=client, epubcheck=False, cover=False)
    assert result.verdict.startswith("REVIEW NEEDED")


def test_verdict_not_reviewed_without_llm(tmp_path):
    result = init_book(STORY, tmp_path, use_llm=False, epubcheck=False, cover=False)
    assert result.verdict.startswith("NOT REVIEWED")


def test_verdict_not_ready_when_claude_leaves_the_contents_scrambled(tmp_path):
    """Claude keeps answering with the stories flattened into one chapter list: the run must say so."""
    source = Source.read(MAGAZINE)
    data = draft_config(analyse(source)).to_yaml_data()
    works = data["structure"].pop("works")
    data["structure"]["chapters"] = [c for w in works for c in w.get("chapters", [])]
    flat = parse_config(data)
    client = ScriptedClient({"plan": [as_answer(flat)], "patch": [as_answer(flat)] * 5})
    result = init_book(MAGAZINE, tmp_path, client=client, epubcheck=False, cover=False)
    assert result.verdict.startswith("NOT READY") and "toc_numbering" in result.verdict
    assert "Status: NOT READY" in (result.book_dir / "book.yaml").read_text().split("source:")[0]
