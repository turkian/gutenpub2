"""Heuristic analysis, workspace and gates (spec: book-init)."""

from __future__ import annotations

import pytest
import yaml
from typer.testing import CliRunner

from conftest import FRENCH, MAGAZINE, NOVEL, STORY, find_line, synthetic
from gutenpub.analyse import analyse, draft_config
from gutenpub.cli import app
from gutenpub.config import parse_config
from gutenpub.gates import run_gates
from gutenpub.gutenberg import parse_header
from gutenpub.init import InitError, init_book
from gutenpub.source import Source
from gutenpub.text import smart_title
from gutenpub.validation import validate_against_source

SAMPLES = {
    NOVEL: ("The Lanterns of Vell", "Mara Quill", "en", 90001, "March 3, 1998"),
    FRENCH: ("Le Phare des Brumes", "Lucien Arvel", "fr", 90002, "November 9, 2004"),
    STORY: ("The Quiet Orchard", "Nell Harrow", "en", 90003, "April 14, 2011"),
    MAGAZINE: ("Uncharted Worlds Magazine, June 1931", "Various", "en", 90004, "February 2, 2012"),
}


@pytest.fixture(scope="module")
def analyses():
    return {path: analyse(Source.read(path)) for path in SAMPLES}


# --------------------------------------------------------------------------- 6.1 header


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_standard_header(path):
    source = Source.read(path)
    header = parse_header(source)
    assert (header.title, header.author, header.language, header.ebook_id, header.release_date) == SAMPLES[
        path
    ]
    assert source.line(header.start_marker).startswith("*** START OF")
    assert source.line(header.end_marker).startswith("*** END OF")
    assert source.line(header.body_start).strip() and source.line(header.body_end).strip()
    assert header.start_marker < header.body_start <= header.body_end < header.end_marker
    assert header.warnings == []


def test_missing_markers():
    text = "Title: Lost\nAuthor: Nobody\nLanguage: English\n\nFirst paragraph.\n\nLast paragraph.\n"
    header = parse_header(Source.from_text(text))
    assert header.title == "Lost"
    assert header.body_start == 5 and header.body_end == 7
    assert any("START marker missing" in w for w in header.warnings)
    assert any("END marker missing" in w for w in header.warnings)


# --------------------------------------------------------------------------- 6.2 probes


def test_novel_structure(analyses):
    a = analyses[NOVEL]
    assert a.toc is not None and len(a.toc.entries) == 8
    assert a.toc.entries[0] == (1, "The Glass Harbour")
    assert a.source.line(a.toc.first).strip() == "Contents"
    assert len(a.chapters) == 8
    for chapter in a.chapters:
        assert a.source.line(chapter.line) == f"CHAPTER {chapter.label.split()[1]}"
        assert chapter.heading_lines == 2 and chapter.title
    assert (a.chapters[0].label, a.chapters[0].title) == ("Chapter I", "The Glass Harbour")
    assert a.chapters[2].title == "The Lamplighter's Daughter"  # the contents list's casing wins
    assert [(s.kind, s.title) for s in a.front] == [("foreword", "Foreword")]
    assert "plain-text table of contents" in [r for _, _, r in a.drops]
    assert [a.source.line(first).strip() for first, _ in a.verse] == ["Light one for the sailor at sea,"]


def test_french_lone_roman_numerals(analyses):
    a = analyses[FRENCH]
    assert len(a.chapters) == 6
    assert [c.label for c in a.chapters[:3]] == ["I", "II", "III"]
    assert a.chapters[0].line == find_line(a.source, "I", a.header.body_start + 20)
    assert all(c.title is None and c.heading_lines == 1 for c in a.chapters)
    assert a.quote_style["guillemets"] > 20
    reasons = [r for _, _, r in a.drops]
    assert reasons == [
        "production credits and transcriber's notes",  # the library's thanks and the editor's note
        "author line repeated from the title page",
        "title repeated from the title page",
    ]


def test_short_story_has_no_chapters(analyses):
    a = analyses[STORY]
    assert a.chapters == [] and a.parts == [] and a.works == []  # one byline is not an anthology
    assert any("no chapter headings" in n for n in a.notes)


def test_short_story_opening_dropped(analyses):
    a = analyses[STORY]
    assert [r for _, _, r in a.drops] == [
        "production credits and transcriber's notes",  # with the transcriber's box under them
        "title repeated from the title page",
        "author line repeated from the title page",
    ]
    box = find_line(a.source, "+---", a.header.body_start)
    first_drop = a.drops[0]
    assert first_drop[0] < box and box + 3 == first_drop[1]  # one drop, not a second one overlapping it


def test_transcribers_box_dropped(analyses):
    a = analyses[MAGAZINE]
    reasons = {(first, last): r for first, last, r in a.drops}
    box = find_line(a.source, "+---", a.header.body_start)
    assert reasons[(box, box + 5)] == "transcriber's note"
    assert "title repeated from the title page" in reasons.values()


def test_story_text_never_taken_for_credits(analyses):
    """'Everything in this garden was produced by nature' opens a paragraph of a story: it must stay."""
    a = analyses[MAGAZINE]
    line = find_line(a.source, "Everything in this garden was produced by nature")
    for first, last, _reason in a.drops:
        assert not (first <= line <= last)


def test_drafts_are_valid_and_preserve_text(analyses):
    from gutenpub.cleanup import clean_book

    for path, a in analyses.items():
        config = draft_config(a)
        validate_against_source(config, a.source)
        assert clean_book(config, a.source).issues == [], path.name


def test_parts_detected():
    lines = []
    for p in (1, 2):
        lines += ["", f"BOOK {['I', 'II'][p - 1]}", ""]
        for c in (1, 2, 3):
            lines += ["", f"CHAPTER {c}", "", f"Text {p}.{c}.", ""]
    a = analyse(synthetic("\n".join(lines)))
    assert [p.label for p, _ in a.parts] == ["Book I", "Book II"]
    assert [[c.label for c in chs] for _, chs in a.parts] == [["Chapter 1", "Chapter 2", "Chapter 3"]] * 2


def test_smart_title():
    assert smart_title("THE PLANT MEN") == "The Plant Men"
    assert smart_title("ISSUS, GODDESS OF LIFE ETERNAL") == "Issus, Goddess of Life Eternal"
    assert smart_title("A Forest Battle") == "A Forest Battle"


# --------------------------------------------------------------------------- 6.3 workspace and draft


def test_new_book(tmp_path):
    result = init_book(NOVEL, tmp_path, use_llm=False, epubcheck=False)
    book_dir = tmp_path / "the-lanterns-of-vell"
    assert result.book_dir == book_dir
    assert (book_dir / "book.txt").read_bytes() == NOVEL.read_bytes()
    text = (book_dir / "book.yaml").read_text()
    assert text.startswith("# Status: NOT REVIEWED: heuristics only")
    assert "# book.yaml for 'The Lanterns of Vell', drafted by `gutenpub init` (heuristics only)." in text
    config = parse_config(yaml.safe_load(text))
    assert len(config.structure.works[0].chapters) == 8


def test_existing_config_protected(tmp_path):
    init_book(STORY, tmp_path, use_llm=False, epubcheck=False)
    book_yaml = tmp_path / "the-quiet-orchard" / "book.yaml"
    book_yaml.write_text("# edited by hand\n" + book_yaml.read_text())
    before = book_yaml.read_bytes()
    with pytest.raises(InitError, match="--force"):
        init_book(STORY, tmp_path, use_llm=False, epubcheck=False)
    assert book_yaml.read_bytes() == before
    init_book(STORY, tmp_path, force=True, use_llm=False, epubcheck=False)
    assert not book_yaml.read_text().startswith("# edited by hand")


def test_no_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))  # no `ant auth login` profile
    monkeypatch.chdir(tmp_path)  # and no .env with a real key
    result = CliRunner().invoke(
        app,
        ["init", str(FRENCH), "--books-dir", str(tmp_path), "--no-check"],
    )
    assert result.exit_code == 0, result.output
    assert "LLM loop skipped" in result.output and "heuristic-only draft" in result.output
    config = parse_config(yaml.safe_load((tmp_path / "le-phare-des-brumes" / "book.yaml").read_text()))
    assert config.meta.language == "fr" and len(config.structure.works[0].chapters) == 6


# --------------------------------------------------------------------------- 6.4 gates


def test_toc_count_mismatch(analyses):
    a = analyses[NOVEL]
    data = draft_config(a).to_yaml_data()
    del data["structure"]["chapters"][5]
    report = run_gates(parse_config(data), a.source, analysis=a, epubcheck=False)
    mismatch = [i for i in report.issues if i.code == "toc_mismatch"]
    assert mismatch and "lists 8 entries" in mismatch[0].message and "7 chapters" in mismatch[0].message


def test_clean_draft_passes_gates(analyses):
    a = analyses[NOVEL]
    report = run_gates(draft_config(a), a.source, analysis=a, epubcheck=False)
    assert report.ok and report.issues == []
    assert report.stats["chapters"] == 8


def test_merged_paragraphs_flagged():
    body = (
        "\n"
        + "\n".join(f"Sentence number {i} of a book typed without blank lines." for i in range(400))
        + "\n"
    )
    source = synthetic(body)
    report = run_gates(draft_config(analyse(source)), source, epubcheck=False)
    assert any(i.code == "long_paragraph" for i in report.issues)


def test_invalid_config_is_an_error(analyses):
    a = analyses[NOVEL]
    data = draft_config(a).to_yaml_data()
    data["structure"]["chapters"][0]["line"] = 999999
    report = run_gates(parse_config(data), a.source, analysis=a, epubcheck=False)
    assert not report.ok and report.errors[0].code == "config"


def test_blank_line_between_every_line_flagged():
    lines = [
        f"this sentence number {i} goes on and on past the end of" if i % 4 else f"line {i} ends here."
        for i in range(60)
    ]
    source = synthetic("\n" + "\n\n".join(lines) + "\n")
    report = run_gates(draft_config(analyse(source)), source, epubcheck=False)
    assert any(i.code == "one_line_paragraphs" for i in report.issues)


def test_short_dialogue_lines_not_flagged(analyses):
    a = analyses[FRENCH]  # chapter IV: one-line replies shouted through the fog
    replies = [g for g in range(a.chapters[3].line, a.chapters[4].line) if a.source.line(g).startswith("«")]
    long_ones = [g for g in replies if len(a.source.line(g)) >= 45]
    assert len(replies) >= 20 and len(long_ones) > 0.3 * len(replies)  # would trip the gate if unpunctuated
    report = run_gates(draft_config(a), a.source, analysis=a, epubcheck=False)
    assert report.issues == []


# --------------------------------------------------------------------------- anthologies


def test_magazine_stories_found_with_their_own_chapters(analyses):
    analysis = analyses[MAGAZINE]
    assert [(w.title, w.author) for w in analysis.works] == [
        ("The Copper Garden", "Iris Calder"),
        ("The Drowned Moon (Part Two of a Three-part Novel)", "Owen Strand"),
        ("The Signal at Dawn", "Ruth Ellery"),  # a byline without underscores
        ("The Glass Men of Orrin", "Felix Marr"),
    ]
    chapters = [[c.label for c in w.chapters] for w in analysis.works]
    assert chapters[1][0] == "Chapter VIII" and len(chapters[1]) == 5  # a serial resumes its numbering
    assert chapters[3][0] == "Chapter I" and len(chapters[3]) == 4
    assert chapters[0] == chapters[2] == []
    assert [(s.title, s.kind) for s in analysis.back] == [
        ("The Reader's Corner", "other")
    ]  # not COVER DESIGN

    config = draft_config(analysis)
    works = config.structure.works
    assert len(works) == 4 and works[1].heading_lines == 3 and works[3].chapters[0].label == "Chapter I"
    assert config.structure.back[0].title == "The Reader's Corner"


def test_synthetic_anthology_and_single_byline():
    from gutenpub.analyse import analyse

    story = "\n\nText of the story, a sentence long enough to be a paragraph.\n"
    anthology = synthetic(
        "\nFIRST STORY\n\n_By Ann Author_\n"
        + story
        + "\nCHAPTER I\n"
        + story
        + "\nCHAPTER II\n"
        + story
        + "\nSecond Story\n\nBy Bob Writer\n"
        + story
    )
    analysis = analyse(anthology)
    assert [(w.title, w.author, len(w.chapters)) for w in analysis.works] == [
        ("First Story", "Ann Author", 2),
        ("Second Story", "Bob Writer", 0),
    ]

    novel = synthetic(
        "\nTHE NOVEL\n\n_By Ann Author_\n" + story + "\nCHAPTER I\n" + story + "\nCHAPTER II\n" + story
    )
    assert analyse(novel).works == []  # one byline is a title page, not an anthology


def test_byline_inside_a_sentence_is_not_a_story():
    from gutenpub.anthology import find_works

    text = synthetic(
        '\n"Spawn of the Stars,"\nby Charles W. Diffin, "Monsters of Moyen," by Arthur J. Burks.\n'
        "\nAnother line\nby Someone Else, and more text follows here.\n"
    )
    assert find_works(text, 1, text.line_count) == []
