"""Heuristic analysis, workspace and gates (spec: book-init)."""

from __future__ import annotations

import pytest
import yaml
from typer.testing import CliRunner

from conftest import BOOKS, synthetic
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
    "gods-of-mars.txt": ("The Gods of Mars", "Edgar Rice Burroughs", "en", 64, "May 1, 1993"),
    "voyage-au-centre-de-la-terre.txt": (
        "Voyage au Centre de la Terre",
        "Jules Verne",
        "fr",
        4791,
        "December 1, 2003",
    ),
    "all-cats-are-gray.txt": ("All cats are gray", "Andre Norton", "en", 29019, "June 1, 2009"),
    "the-eyes-have-it.txt": ("The Eyes Have It", "Philip K. Dick", "en", 31516, "March 6, 2010"),
    "astounding-1930-12.txt": (
        "Astounding Stories of Super-Science, December 1930",
        "Various",
        "en",
        30691,
        "December 17, 2009",
    ),
}


@pytest.fixture(scope="module")
def analyses():
    return {name: analyse(Source.read(BOOKS / name)) for name in SAMPLES}


# --------------------------------------------------------------------------- 6.1 header


@pytest.mark.parametrize("name", SAMPLES)
def test_standard_header(name):
    source = Source.read(BOOKS / name)
    header = parse_header(source)
    assert (header.title, header.author, header.language, header.ebook_id, header.release_date) == SAMPLES[
        name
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


def test_gods_of_mars_structure(analyses):
    a = analyses["gods-of-mars.txt"]
    assert a.toc is not None and len(a.toc.entries) == 22
    assert a.toc.entries[0] == (1, "The Plant Men")
    assert a.source.line(a.toc.first).strip() == "Contents"
    assert len(a.chapters) == 22
    for chapter in a.chapters:
        assert a.source.line(chapter.line) == f"CHAPTER {chapter.label.split()[1]}"
        assert chapter.heading_lines == 2 and chapter.title
    assert (a.chapters[0].label, a.chapters[0].title) == ("Chapter I", "The Plant Men")
    assert [(s.kind, s.title) for s in a.front] == [("foreword", "Foreword")]
    assert "plain-text table of contents" in [r for _, _, r in a.drops]


def test_verne_lone_roman_numerals(analyses):
    a = analyses["voyage-au-centre-de-la-terre.txt"]
    assert len(a.chapters) == 45
    assert [c.label for c in a.chapters[:3]] == ["I", "II", "III"] and a.chapters[0].line == 58
    assert all(c.title is None and c.heading_lines == 1 for c in a.chapters)
    assert a.quote_style["guillemets"] > 400


def test_short_stories_have_no_chapters(analyses):
    for name in ("all-cats-are-gray.txt", "the-eyes-have-it.txt"):
        a = analyses[name]
        assert a.chapters == [] and a.parts == []
        assert any("no chapter headings" in n for n in a.notes)


def test_norton_boxes_and_title_art(analyses):
    reasons = {(a, b): r for a, b, r in analyses["all-cats-are-gray.txt"].drops}
    assert reasons[(353, 360)] == "transcriber's note"
    assert "title repeated from the title page" in reasons.values()


def test_story_text_never_taken_for_credits(analyses):
    """'…was produced by nature.' in an Astounding story must stay."""
    for a, b, _reason in analyses["astounding-1930-12.txt"].drops:
        assert not (a <= 609 <= b)


def test_drafts_are_valid_and_preserve_text(analyses):
    from gutenpub.cleanup import clean_book

    for name, a in analyses.items():
        config = draft_config(a)
        validate_against_source(config, a.source)
        assert clean_book(config, a.source).issues == [], name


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
    result = init_book(BOOKS / "gods-of-mars.txt", tmp_path, use_llm=False, epubcheck=False)
    book_dir = tmp_path / "the-gods-of-mars"
    assert result.book_dir == book_dir
    assert (book_dir / "book.txt").read_bytes() == (BOOKS / "gods-of-mars.txt").read_bytes()
    text = (book_dir / "book.yaml").read_text()
    assert text.startswith("# Status: NOT REVIEWED: heuristics only")
    assert "# book.yaml for 'The Gods of Mars', drafted by `gutenpub init` (heuristics only)." in text
    config = parse_config(yaml.safe_load(text))
    assert len(config.structure.works[0].chapters) == 22


def test_existing_config_protected(tmp_path):
    init_book(BOOKS / "the-eyes-have-it.txt", tmp_path, use_llm=False, epubcheck=False)
    book_yaml = tmp_path / "the-eyes-have-it" / "book.yaml"
    book_yaml.write_text("# edited by hand\n" + book_yaml.read_text())
    before = book_yaml.read_bytes()
    with pytest.raises(InitError, match="--force"):
        init_book(BOOKS / "the-eyes-have-it.txt", tmp_path, use_llm=False, epubcheck=False)
    assert book_yaml.read_bytes() == before
    init_book(BOOKS / "the-eyes-have-it.txt", tmp_path, force=True, use_llm=False, epubcheck=False)
    assert not book_yaml.read_text().startswith("# edited by hand")


def test_no_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))  # no `ant auth login` profile
    monkeypatch.chdir(tmp_path)  # and no .env with a real key
    result = CliRunner().invoke(
        app,
        ["init", str(BOOKS / "voyage-au-centre-de-la-terre.txt"), "--books-dir", str(tmp_path), "--no-check"],
    )
    assert result.exit_code == 0, result.output
    assert "LLM loop skipped" in result.output and "heuristic-only draft" in result.output
    config = parse_config(
        yaml.safe_load((tmp_path / "voyage-au-centre-de-la-terre" / "book.yaml").read_text())
    )
    assert config.meta.language == "fr" and len(config.structure.works[0].chapters) == 45


# --------------------------------------------------------------------------- 6.4 gates


def test_toc_count_mismatch(analyses):
    a = analyses["gods-of-mars.txt"]
    data = draft_config(a).to_yaml_data()
    del data["structure"]["chapters"][5]
    report = run_gates(parse_config(data), a.source, analysis=a, epubcheck=False)
    mismatch = [i for i in report.issues if i.code == "toc_mismatch"]
    assert mismatch and "lists 22 entries" in mismatch[0].message and "21 chapters" in mismatch[0].message


def test_clean_draft_passes_gates(analyses):
    a = analyses["gods-of-mars.txt"]
    report = run_gates(draft_config(a), a.source, analysis=a, epubcheck=False)
    assert report.ok and report.issues == []
    assert report.stats["chapters"] == 22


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
    a = analyses["gods-of-mars.txt"]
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
    a = analyses["voyage-au-centre-de-la-terre.txt"]  # chapter XXVIII: shouted one-line replies
    report = run_gates(draft_config(a), a.source, analysis=a, epubcheck=False)
    assert report.issues == []


# --------------------------------------------------------------------------- anthologies


def test_astounding_stories_found_with_their_own_chapters():
    from pathlib import Path

    from gutenpub.analyse import analyse

    analysis = analyse(Source.read(Path(BOOKS / "astounding-1930-12.txt")))
    assert [(w.title, w.author) for w in analysis.works] == [
        ("Slaves of the Dust", "Sophie Wenzel Ellis"),
        ("The Pirate Planet (Part Two of a Four-part Novel)", "Charles W. Diffin"),
        ("The Sea Terror", "Captain S. P. Meek"),
        ("Gray Denim", "Harl Vincent"),
        ("The Ape-Men of Xlotli", "David R. Sparks"),
    ]
    chapters = [[c.label for c in w.chapters] for w in analysis.works]
    assert chapters[1][0] == "Chapter VIII" and len(chapters[1]) == 5
    assert chapters[4][0] == "Chapter I" and len(chapters[4]) == 13
    assert chapters[0] == chapters[2] == chapters[3] == []
    assert [(s.title, s.kind) for s in analysis.back] == [("The Reader's Corner", "other")]

    config = draft_config(analysis)
    works = config.structure.works
    assert len(works) == 5 and works[1].heading_lines == 3 and works[4].chapters[0].label == "Chapter I"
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
