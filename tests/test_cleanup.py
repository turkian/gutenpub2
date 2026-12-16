"""Source text -> sections and blocks (spec: book-cleanup)."""

from __future__ import annotations

from conftest import BOOKS, body_bounds, find_line, make_config, synthetic
from gutenpub.blocks import EM_CLOSE, EM_OPEN, Caption, LineBlock, Paragraph, plain
from gutenpub.cleanup import check_visible_text, clean_book, collect_removals
from gutenpub.source import Source


def all_blocks(content):
    return [block for section in content.sections() for block in section.blocks]


def all_text(content) -> str:
    parts = [
        " ".join(block.rows) if isinstance(block, LineBlock) else getattr(block, "text", "")
        for block in all_blocks(content)
    ]
    return plain("\n".join(parts))


def verne_config(verne, **extra):
    sections = {"structure": {"chapters": [{"line": 58, "label": "I"}, {"line": 134, "label": "II"}]}}
    sections.update(extra)
    return make_config(verne, "fr", **sections)


# --------------------------------------------------------------------------- 3.1 reading


def test_source_normalised_and_sliced():
    path = BOOKS / "gods-of-mars.txt"
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    source = Source.read(path)
    assert source.line(1) == "The Project Gutenberg eBook of The Gods of Mars"
    assert not any("\r" in line for line in source.lines)

    content = clean_book(make_config(source), source)
    text = all_text(content)
    assert "Project Gutenberg License" not in text and "PROJECT GUTENBERG LICENSE" not in text
    assert "Twelve years had passed" in text
    assert content.removals[0].reason == "Project Gutenberg header"
    assert content.removals[1].reason == "Project Gutenberg licence and footer"


def test_build_leaves_source_intact(tmp_path, verne):
    path = tmp_path / "book.txt"
    original = (BOOKS / "voyage-au-centre-de-la-terre.txt").read_bytes()
    path.write_bytes(original)
    source = Source.read(path)
    clean_book(make_config(source, "fr"), source)
    assert path.read_bytes() == original


# --------------------------------------------------------------------------- 3.2 structure


def test_roman_numeral_heading(verne):
    content = clean_book(verne_config(verne), verne)
    chapter = content.works[0].children[0]
    assert chapter.heading == "I" and chapter.heading_lines == (58,)
    assert all(58 not in block.lines for block in chapter.blocks)
    assert plain(chapter.blocks[0].text).startswith("Le 24 mai 1863")


def test_two_line_heading_consumed(gods):
    config = make_config(
        gods,
        structure={
            "chapters": [
                {"line": gods.lines.index("CHAPTER I") + 1, "heading_lines": 2, "label": "Chapter I"}
            ]
        },
    )
    chapter = clean_book(config, gods).works[0].children[0]
    assert chapter.heading_lines == (70, 71)
    assert "THE PLANT MEN" not in " ".join(plain(b.text) for b in chapter.blocks if isinstance(b, Paragraph))


def test_title_from_source_when_not_given(verne):
    config = make_config(verne, "fr", structure={"chapters": [{"line": 58}]})
    assert clean_book(config, verne).works[0].children[0].heading == "I"


def test_no_structure_makes_one_chapterless_work():
    source = synthetic("\nOne paragraph\nwrapped.\n\nAnother one.\n")
    content = clean_book(make_config(source), source)
    work = content.works[0]
    assert work.implicit and work.children == []
    assert [plain(b.text) for b in work.blocks] == ["One paragraph wrapped.", "Another one."]


def test_preamble_kept_when_not_dropped():
    source = synthetic("\nA dedication.\n\nCHAPTER I\n\nText.\n")
    config = make_config(source, structure={"chapters": [{"line": find_line(source, "CHAPTER I")}]})
    content = clean_book(config, source)
    assert content.front[0].level == "preamble"
    assert plain(content.front[0].blocks[0].text) == "A dedication."


# --------------------------------------------------------------------------- 3.3 removals


def test_plain_text_toc_dropped(gods):
    first, last = find_line(gods, "Contents"), find_line(gods, "CHAPTER XXII.")
    config = make_config(gods, drop=[{"lines": [first, last], "reason": "plain-text table of contents"}])
    content = clean_book(config, gods)
    assert "The Plant Men" not in all_text(content)
    logged = [r for r in content.removals if r.reason == "plain-text table of contents"]
    assert logged and (logged[0].first, logged[0].last) == (first, last)
    assert logged[0].count == 23


def test_pattern_drop_logged(verne):
    config = verne_config(
        verne, drop=[{"pattern": r"^(Editorial note|Note de l'éditeur):", "reason": "editor notes"}]
    )
    removals = collect_removals(config, verne)
    entry = next(r for r in removals.log if r.reason == "editor notes")
    assert entry.count == 2
    assert "Editorial note" not in all_text(clean_book(config, verne))


def test_removed_line_inside_paragraph_does_not_split_it():
    source = synthetic("\nFirst half of the\n[Pg 12]\nsentence ends here.\n")
    config = make_config(source, drop=[{"pattern": r"^\[Pg \d+\]$", "reason": "page number"}])
    blocks = all_blocks(clean_book(config, source))
    assert [plain(b.text) for b in blocks] == ["First half of the sentence ends here."]


# --------------------------------------------------------------------------- 3.4 paragraphs and line blocks


def test_hard_wrapped_paragraph(verne):
    paragraph = clean_book(verne_config(verne), verne, apply_typography=False).works[0].children[0].blocks[0]
    assert paragraph.lines == (61, 62, 63, 64)
    assert paragraph.text == (
        "Le 24 mai 1863, un dimanche, mon oncle, le professeur Lidenbrock, revint précipitamment "
        "vers sa petite maison située au numéro 19 de König-strasse, l'une des plus anciennes rues "
        "du vieux quartier de Hambourg."
    )


def test_inner_double_spaces_collapsed(verne):
    content = clean_book(verne_config(verne), verne, apply_typography=False)
    assert "  " not in all_text(content)
    assert "MM. Humphry Davy" in all_text(content)


def test_poem_kept():
    body = (
        "\nShe said:\n\n    The sea is calm,\n      the night is long;\n\n    Sleep now.\n\nThen she left.\n"
    )
    source = synthetic(body)
    first, last = find_line(source, "The sea"), find_line(source, "Sleep now")
    config = make_config(source, blocks=[{"lines": [first, last], "kind": "verse"}])
    blocks = all_blocks(clean_book(config, source))
    verse = next(b for b in blocks if isinstance(b, LineBlock))
    assert verse.kind == "verse"
    assert verse.rows == ["The sea is calm,", "  the night is long;", "", "Sleep now."]
    assert [plain(b.text) for b in blocks if isinstance(b, Paragraph)] == ["She said:", "Then she left."]


def test_section_break():
    source = synthetic("\nBefore.\n\n       *       *       *\n\nAfter.\n")
    kinds = [type(b).__name__ for b in all_blocks(clean_book(make_config(source), source))]
    assert kinds == ["Paragraph", "Break", "Paragraph"]


# --------------------------------------------------------------------------- 3.5 emphasis


def test_italic_across_lines(verne):
    content = clean_book(verne_config(verne), verne, apply_typography=False)
    paragraph = next(b for b in all_blocks(content) if "Cristallographie" in b.text)
    assert f"{EM_OPEN}Traité de Cristallographie transcendante{EM_CLOSE}," in paragraph.text


def test_unpaired_underscore_kept():
    source = synthetic("\nA snake_case word, a lone _ mark and _half open.\n")
    text = all_blocks(clean_book(make_config(source), source, apply_typography=False))[0].text
    assert text == "A snake_case word, a lone _ mark and _half open."


def test_emphasis_in_verse_spanning_rows():
    source = synthetic("\n_One line\nand the next_ end\n")
    config = make_config(
        source, blocks=[{"lines": [find_line(source, "_One"), find_line(source, "and the")]}]
    )
    rows = all_blocks(clean_book(config, source))[0].rows
    assert rows == [f"{EM_OPEN}One line{EM_CLOSE}", f"{EM_OPEN}and the next{EM_CLOSE} end"]


# --------------------------------------------------------------------------- 3.6 illustrations


def test_caption_kept_gods_style(gods):
    content = clean_book(make_config(gods), gods)
    captions = [b for b in all_blocks(content) if isinstance(b, Caption)]
    assert [plain(c.text) for c in captions] == [
        "The cold, hollow eye of a revolver sought the centre of my forehead."
    ]
    assert "[Illustration" not in all_text(content)
    assert any(r.reason == "illustration marker without caption" for r in content.removals)


def test_caption_with_colon_form():
    source = synthetic("\n[Illustration: The cold, hollow eye\nof a revolver]\n")
    blocks = all_blocks(clean_book(make_config(source), source))
    assert isinstance(blocks[0], Caption) and plain(blocks[0].text) == "The cold, hollow eye of a revolver"


def test_captions_dropped_when_configured(gods):
    content = clean_book(make_config(gods, illustrations={"captions": "drop"}), gods)
    assert not any(isinstance(b, Caption) for b in all_blocks(content))
    # The caption repeats the end of the previous paragraph; only its own block must be gone.
    assert not any(plain(b.text).startswith("The cold, hollow eye") for b in all_blocks(content))
    assert any("captions: drop" in r.reason for r in content.removals)
    assert content.issues == []


# --------------------------------------------------------------------------- 3.7 visible-text check


def test_normalising_preserves_text(verne, gods):
    assert clean_book(verne_config(verne), verne).issues == []
    assert clean_book(make_config(gods), gods).issues == []


def test_full_books_preserve_text():
    for name, language in [("gods-of-mars.txt", "en"), ("voyage-au-centre-de-la-terre.txt", "fr")]:
        source = Source.read(BOOKS / name)
        assert clean_book(make_config(source, language), source).issues == [], name


def test_lost_line_detected(verne):
    config = verne_config(verne)
    content = clean_book(config, verne, apply_typography=False)
    chapter = content.works[0].children[0]
    lost = chapter.blocks.pop(1)  # a rule "forgets" a paragraph
    issues = check_visible_text(content, verne, collect_removals(config, verne))
    assert issues and issues[0].path == "structure.chapters[0]"
    assert issues[0].line == lost.lines[0] and "line lost" in issues[0].message


def test_changed_text_detected(verne):
    config = verne_config(verne)
    content = clean_book(config, verne, apply_typography=False)
    paragraph = content.works[0].children[0].blocks[0]
    paragraph.text = paragraph.text.replace("Hambourg", "Hamburg")
    issues = check_visible_text(content, verne, collect_removals(config, verne))
    assert len(issues) == 1 and issues[0].line == 61 and "text changed" in issues[0].message


def test_body_bounds_helper_matches_markers(verne):
    bounds = body_bounds(verne)
    assert verne.line(bounds["start"] - 1).startswith("*** START")
