"""Lessons from the Moby-Dick run (design D15): a contents entry wrapped onto two lines, a
warning Claude could not dismiss, stale heuristic notes, and open questions that got lost."""

from __future__ import annotations

from conftest import BOOKS, make_config, synthetic
from gutenpub.analyse import analyse, draft_config
from gutenpub.audit import audit_content
from gutenpub.cleanup import clean_book
from gutenpub.config import dump_config
from gutenpub.init import init_book
from gutenpub.llm import ScriptedClient
from gutenpub.loop import cited_lines, run_loop

NO_ISSUES = {"issues": []}


def answer(config, notes=(), dismissed=()):
    return {"book_yaml": dump_config(config), "notes": list(notes), "dismissed": list(dismissed)}


def book_with_contents(chapters: int = 6, wrap: int | None = 3, filler: int = 12):
    """Title, a plain-text contents list (entry `wrap` wraps onto a second line), then chapters."""
    lines = ["MY BOOK", "", "CONTENTS", ""]
    for n in range(1, chapters + 1):
        if n == wrap:
            lines += [f"CHAPTER {n}. A Title So Long That It Wraps Onto", "the Next Line.", ""]
        else:
            lines += [f"CHAPTER {n}. Title {n}.", ""]
    lines += [""]
    for n in range(1, chapters + 1):
        lines += (
            [f"CHAPTER {n}.", ""]
            + [f"Sentence {k} of chapter {n} goes on here." for k in range(filler)]
            + [""]
        )
    return synthetic("\n".join(lines))


# --------------------------------------------------------------------------- 1. contents detector


def test_wrapped_contents_entry_keeps_the_list_whole():
    analysis = analyse(book_with_contents())
    assert analysis.toc is not None and len(analysis.toc.entries) == 6
    assert analysis.source.line(analysis.toc.first) == "CONTENTS"


def test_long_contents_list_is_dropped_whole():
    """Moby-Dick: 135 entries run past the opening window; the drop must still cover them all."""
    source = book_with_contents(chapters=90, wrap=73, filler=3)
    analysis = analyse(source)
    config = draft_config(analysis)
    toc = analysis.toc
    assert toc is not None and len(toc.entries) == 90
    assert any(d.lines[0] <= toc.first and toc.last <= d.lines[1] for d in config.drop)
    assert len(config.structure.works[0].chapters) == 90
    assert not any("not dropped" in note for note in analysis.notes)


# --------------------------------------------------------------------------- 2. dismissals


def short_story():
    """An untitled opening the gates warn about (`unplaced_text`), then two chapters."""
    source = synthetic(
        "\n".join(
            [
                "",
                "A NOTE FROM THE AUTHOR",
                "",
                "Read this first, it matters.",
                "",
                "CHAPTER I",
                "",
                "The first chapter text runs on.",
                "",
                "CHAPTER II",
                "",
                "The second chapter text runs on.",
                "",
            ]
        )
    )
    chapters = [
        {"line": source.lines.index(f"CHAPTER {n}") + 1, "label": f"Chapter {n}"} for n in ("I", "II")
    ]
    return source, make_config(source, structure={"chapters": chapters})


def test_warning_dismissed_with_a_reason_ends_the_run_ready(tmp_path):
    source, config = short_story()
    first = source.lines.index("A NOTE FROM THE AUTHOR") + 1
    reason = "the author's note is part of the book and reads well before Chapter I"
    client = ScriptedClient(
        {
            "plan": [answer(config)],
            "review": [NO_ISSUES],
            "patch": [
                answer(
                    config,
                    ["kept the note"],
                    [
                        {"code": "unplaced_text", "line": first - 1, "reason": reason},
                        {"code": "unplaced_text", "line": first, "reason": reason},
                    ],
                )
            ],
        }
    )
    (tmp_path / "b").mkdir()
    outcome = run_loop(tmp_path / "b", source, analyse(source), config, client=client, epubcheck=False)
    assert outcome.stop_reason == "converged"
    assert len(outcome.dismissed) == 1 and reason in outcome.dismissed[0]
    assert any("refused" in note for note in outcome.notes)  # the dismissal with the wrong line
    second_review = [p for step, p in client.prompts if step == "review"][1]
    assert (
        "dismissed warning:" in second_review
        and "unplaced_text"
        not in second_review.split("Excerpts")[0]
        .split("Findings of the deterministic checks:")[1]
        .split("Notes from")[0]
    )


def test_errors_and_review_findings_cannot_be_dismissed(tmp_path):
    source, config = short_story()
    finding = {"issues": [{"line": 10, "problem": "a heading is wrong", "fix": "fix it"}]}
    client = ScriptedClient(
        {
            "plan": [answer(config)],
            "review": [finding],
            "patch": [answer(config, [], [{"code": "review", "line": 10, "reason": "it is fine"}])],
        }
    )
    (tmp_path / "b").mkdir()
    outcome = run_loop(tmp_path / "b", source, analyse(source), config, client=client, epubcheck=False)
    assert outcome.dismissed == []
    assert outcome.stop_reason == "no_progress"


def test_verdict_and_book_yaml_list_dismissals(tmp_path):
    source, _config = short_story()
    path = tmp_path / "story.txt"
    path.write_text(source.text, encoding="utf-8")
    from gutenpub.gates import run_gates
    from gutenpub.source import Source

    source = Source.read(path)
    analysis = analyse(source)
    draft = draft_config(analysis)
    warnings = [
        i
        for i in run_gates(draft, source, analysis=analysis, epubcheck=False).issues
        if i.severity == "warning" and i.code not in ("review", "package")
    ]
    assert warnings, "the fixture needs a deterministic warning"
    dismissals = [
        {"code": w.code, "line": w.line or 0, "reason": "checked: correct for this story"} for w in warnings
    ]
    client = ScriptedClient(
        {"plan": [answer(draft)], "review": [NO_ISSUES], "patch": [answer(draft, [], dismissals)]}
    )
    result = init_book(path, tmp_path / "books", client=client, epubcheck=False, cover=False)
    assert result.verdict.startswith("READY") and "dismissed with a reason" in result.verdict
    text = (result.book_dir / "book.yaml").read_text()
    assert (
        "# Warnings Claude dismissed, with the reason:" in text and "checked: correct for this story" in text
    )


# --------------------------------------------------------------------------- 3. stale notes


def test_heuristic_notes_left_out_once_claude_reviewed(tmp_path):
    source_path = BOOKS / "astounding-1930-12.txt"
    from gutenpub.source import Source

    draft = draft_config(analyse(Source.read(source_path)))
    client = ScriptedClient({"plan": [answer(draft, ["grouped the five stories"])], "review": [NO_ISSUES]})
    result = init_book(source_path, tmp_path, client=client, epubcheck=False, cover=False)
    header = (result.book_dir / "book.yaml").read_text().split("source:")[0]
    assert "kept before the first heading (review)" not in header
    assert "# Claude's notes:" in header and "plan: grouped the five stories" in header


def test_heuristic_notes_kept_without_llm(tmp_path):
    result = init_book(
        BOOKS / "astounding-1930-12.txt", tmp_path, use_llm=False, epubcheck=False, cover=False
    )
    assert "kept before the first heading (review)" in (result.book_dir / "book.yaml").read_text()


# --------------------------------------------------------------------------- 4. open questions


def hymn_book():
    body = ["", "CHAPTER I", "", "The chaplain gave out the hymn, and the congregation sang.", ""]
    body += [
        "  The ribs and terrors in the whale, Arched over me a dismal gloom,",
        "  While all God's sun-lit waves rolled by.",
        "",
        "  I saw the opening maw of hell, With endless pains and sorrows there;",
        "  Which none but they that feel can tell.",
        "",
    ]
    for k in range(8):
        body += [f"Ordinary paragraph {k} of the chapter, long enough to read as prose text.", ""]
    body += ["", "CHAPTER II", "", "More text.", ""]
    source = synthetic("\n".join(body))
    chapters = [{"line": source.lines.index(f"CHAPTER {n}") + 1} for n in ("I", "II")]
    return source, make_config(source, structure={"chapters": chapters})


def test_indented_passage_is_a_hint_with_its_lines():
    source, config = hymn_book()
    hints = audit_content(clean_book(config, source), source).hints
    first = source.lines.index("  The ribs and terrors in the whale, Arched over me a dismal gloom,") + 1
    assert any(h.startswith(f"lines {first}-{first + 4} are indented") for h in hints)


def test_indented_hint_says_quote_when_lines_run_to_the_wrap_width():
    """Verse the plain text wraps like prose (Moby-Dick's hymn): `verse` would keep false breaks."""
    source, config = hymn_book()
    hint = next(h for h in audit_content(clean_book(config, source), source).hints if "are indented" in h)
    assert "run to the wrap width" in hint and "use `quote`" in hint


def test_indented_hint_says_verse_when_lines_stop_short():
    body = ["", "CHAPTER I", "", "The sailors struck up their song as the anchor came home.", ""]
    body += [
        "  Farewell and adieu to you,",
        "  Spanish ladies,",
        "  Farewell and adieu to you,",
        "  ladies of Spain!",
        "",
    ]
    for k in range(8):
        body += [f"Ordinary paragraph {k} of the chapter, long enough to read as prose text.", ""]
    body += ["", "CHAPTER II", "", "More text.", ""]
    source = synthetic("\n".join(body))
    chapters = [{"line": source.lines.index(f"CHAPTER {n}") + 1} for n in ("I", "II")]
    config = make_config(source, structure={"chapters": chapters})
    hint = next(h for h in audit_content(clean_book(config, source), source).hints if "are indented" in h)
    assert "stop short of the wrap width" in hint and "`verse`" in hint and "use `quote`" not in hint


def test_open_question_reaches_the_review_with_its_lines(tmp_path):
    source, config = hymn_book()
    first = source.lines.index("  The ribs and terrors in the whale, Arched over me a dismal gloom,") + 1
    note = f"The hymn at lines {first}-{first + 4} may deserve a verse block; not checked."
    client = ScriptedClient({"plan": [answer(config, [note])], "review": [NO_ISSUES]})
    (tmp_path / "b").mkdir()
    run_loop(tmp_path / "b", source, analyse(source), config, client=client, epubcheck=False)
    review = next(p for step, p in client.prompts if step == "review")
    assert f"plan: {note}" in review
    assert f"### lines {first}-{first + 4}, named in the notes or hints" in review
    assert "The ribs and terrors" in review


def test_cited_lines():
    assert cited_lines(["see line 12 and lines 30-33", "lines 5 to 9", "line 99999"], 1000) == [
        (12, 12),
        (30, 33),
        (5, 9),
    ]


# --------------------------------------------------------------------------- quote blocks and answers


def test_quote_block_reflows_and_sets_apart():
    source, config = hymn_book()
    first = source.lines.index("  The ribs and terrors in the whale, Arched over me a dismal gloom,") + 1
    data = config.to_yaml_data()
    data["blocks"] = [{"lines": [first, first + 4], "kind": "quote"}]
    from gutenpub.blocks import LineBlock
    from gutenpub.config import parse_config
    from gutenpub.html import render_block

    config = parse_config(data)
    content = clean_book(config, source)
    assert content.issues == []  # no text lost
    block = next(b for s in content.sections() for b in s.blocks if isinstance(b, LineBlock))
    assert block.kind == "quote"
    assert [r for r in block.rows if r] == [
        (
            "The ribs and terrors in the whale, Arched over me a dismal gloom, "
            "While all God’s sun-lit waves rolled by."
        ),
        (
            "I saw the opening maw of hell, With endless pains and sorrows there; "
            "Which none but they that feel can tell."
        ),
    ]
    html = render_block(block)
    assert html.startswith('<blockquote class="quote"><p>The ribs') and html.count("<p>") == 2
    assert not any("are indented" in h for h in audit_content(content, source).hints)


def test_review_answers_kept_and_unanswered_hint_needs_review(tmp_path):
    source, config = hymn_book()
    path = tmp_path / "hymn.txt"
    path.write_text(source.text, encoding="utf-8")
    from gutenpub.source import Source

    source = Source.read(path)
    first = source.lines.index("  The ribs and terrors in the whale, Arched over me a dismal gloom,") + 1
    data = config.to_yaml_data()
    data["source"]["sha256"] = source.sha256
    from gutenpub.config import parse_config

    config = parse_config(data)
    silent = ScriptedClient({"plan": [answer(config)], "review": [{"issues": [], "answers": []}]})
    result = init_book(path, tmp_path / "a", client=silent, epubcheck=False, cover=False)
    assert result.verdict.startswith("REVIEW NEEDED")
    assert "hint the review did not answer: lines" in (result.book_dir / "book.yaml").read_text()

    reply = {
        "issues": [],
        "answers": [
            {
                "about": f"lines {first}-{first + 4}: the hymn",
                "decision": "accepted",
                "reason": "kept as prose on purpose",
            }
        ],
    }
    answered = ScriptedClient({"plan": [answer(config)], "review": [reply]})
    result = init_book(path, tmp_path / "b", client=answered, epubcheck=False, cover=False, force=True)
    assert result.verdict.startswith("READY")
    text = (result.book_dir / "book.yaml").read_text()
    assert "# Review answers to the hints and open questions:" in text
    assert f"lines {first}-{first + 4}: the hymn: accepted (kept as prose on purpose)" in text


def test_preformatted_keeps_spacing_and_characters():
    source = synthetic(
        "\n".join(
            [
                "",
                "CHAPTER I",
                "",
                "The professor read the cipher:",
                "",
                "    a_b_  c  , d",
                "    e     _f_g  ; h",
                "",
                "He frowned.",
                "",
            ]
        )
    )
    first = source.lines.index("    a_b_  c  , d") + 1
    config = make_config(
        source,
        language="fr",
        typography={"profile": "fr"},
        structure={"chapters": [{"line": source.lines.index("CHAPTER I") + 1}]},
        blocks=[{"lines": [first, first + 1], "kind": "preformatted"}],
    )
    from gutenpub.blocks import LineBlock

    content = clean_book(config, source)
    block = next(b for s in content.sections() for b in s.blocks if isinstance(b, LineBlock))
    assert block.rows == ["a_b_  c  , d", "e     _f_g  ; h"]
