"""Best-practices audit of the built book (spec: book-init, book-build; design D14)."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from PIL import Image

from conftest import make_config, synthetic
from gutenpub.analyse import analyse
from gutenpub.audit import audit_content
from gutenpub.cleanup import clean_book
from gutenpub.config import dump_config
from gutenpub.epub import epub_files, file_as
from gutenpub.gates import GateReport, run_gates
from gutenpub.init import InitResult
from gutenpub.issues import GateIssue
from gutenpub.llm import ScriptedClient
from gutenpub.loop import run_loop
from gutenpub.package_audit import audit_package
from gutenpub.pages import render_book

MODIFIED = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
NO_ISSUES = {"issues": []}


def three_chapters(declared: int = 3):
    """A short novel with three chapters, of which only `declared` are in book.yaml."""
    body = []
    for n, numeral in enumerate(("I", "II", "III"), 1):
        body += [
            "",
            f"CHAPTER {numeral}",
            "",
            f"The text of chapter {n} goes on for a while, then it ends.",
            "",
        ]
    source = synthetic("\n".join(body))
    chapters = [
        {"line": source.lines.index(f"CHAPTER {numeral}") + 1, "label": f"Chapter {numeral}"}
        for numeral in ("I", "II", "III")[:declared]
    ]
    config = make_config(source, structure={"chapters": chapters})
    config.meta.title, config.meta.author, config.meta.gutenberg_id = "Three Chapters", "Jane Q. Writer", 1
    return source, config


@pytest.fixture(scope="module")
def package() -> dict[str, bytes]:
    source, config = three_chapters()
    content = clean_book(config, source)
    rendered = render_book(config, content, lambda page: f"{page}.xhtml", "../images/cover.jpg")
    buffer = io.BytesIO()
    Image.new("RGB", (16, 26), "navy").save(buffer, "JPEG")
    return dict(epub_files(config.meta, rendered, buffer.getvalue(), MODIFIED))


def edited(files: dict[str, bytes], path: str, old: str, new: str) -> dict[str, bytes]:
    text = files[path].decode()
    assert old in text, old
    return {**files, path: text.replace(old, new, 1).encode()}


def faults(files) -> list[str]:
    return [f"{i.severity}: {i.message}" for i in audit_package(files).issues]


# --------------------------------------------------------------------------- package


def test_gutenpub_package_follows_the_best_practices(package):
    audit = audit_package(package)
    assert audit.issues == []
    assert audit.stats["contents_entries"] == 5  # three chapters, the licence and the colophon
    assert audit.stats["words_in_body_matter"] > 30


def test_pages_say_which_matter_they_are(package):
    assert b'<body class="titlepage" epub:type="frontmatter">' in package["OEBPS/text/title.xhtml"]
    assert b'epub:type="bodymatter"' in package["OEBPS/text/chapter-001.xhtml"]
    assert b'epub:type="backmatter"' in package["OEBPS/text/colophon.xhtml"]


def test_creator_sort_name():
    assert file_as("Jules Verne") == "Verne, Jules"
    assert file_as("Honoré de Balzac") == "Balzac, Honoré de"
    assert file_as("Various") is None and file_as("Plato") is None


@pytest.mark.parametrize(
    ("path", "old", "new", "expected"),
    [
        ("OEBPS/content.opf", "<dc:language>en</dc:language>", "", "error: the package has no dc:language"),
        (
            "OEBPS/content.opf",
            '<meta property="dcterms:modified">',
            '<meta property="x:y">',
            "dcterms:modified",
        ),
        (
            "OEBPS/content.opf",
            'property="role"',
            'property="x"',
            "warning: dc:creator has no role refinement",
        ),
        (
            "OEBPS/content.opf",
            'properties="cover-image"',
            "",
            "error: no manifest item is marked as the cover",
        ),
        (
            "OEBPS/content.opf",
            '<meta property="schema:accessibilitySummary">',
            '<meta property="x:s">',
            "warning: the accessibility metadata lacks schema:accessibilitySummary",
        ),
        (
            "OEBPS/nav.xhtml",
            '<a epub:type="bodymatter"',
            '<a epub:type="x"',
            "landmarks do not point at the bodymatter",
        ),
        (
            "OEBPS/text/chapter-002.xhtml",
            "<p ",
            '<p style="color:red" ',
            "error: chapter-002.xhtml has inline style",
        ),
        (
            "OEBPS/text/chapter-002.xhtml",
            ' lang="en"',
            ' lang="fr"',
            "error: chapter-002.xhtml does not declare",
        ),
        ("OEBPS/text/chapter-002.xhtml", ' epub:type="bodymatter"', "", "front, body or back matter"),
        (
            "OEBPS/text/chapter-002.xhtml",
            "</h1>",
            "</h1><h3>Scene</h3>",
            "error: chapter-002.xhtml skips a heading",
        ),
        ("OEBPS/text/chapter-002.xhtml", "<h1", "<h1>Chapter</h1><h1", "splits one heading"),
        (
            "OEBPS/css/book.css",
            "body {",
            "body { position: fixed; ",
            "warning: book.css uses `position: fixed`",
        ),
        ("OEBPS/css/book.css", "body {", "body { font-size: 12px; ", "absolute font size"),
    ],
)
def test_package_faults_are_found(package, path, old, new, expected):
    assert any(expected in fault for fault in faults(edited(package, path, old, new)))


def test_contents_must_follow_the_reading_order(package):
    nav = package["OEBPS/nav.xhtml"].decode()
    swapped = nav.replace("chapter-001.xhtml", "TMP").replace("chapter-002.xhtml", "chapter-001.xhtml")
    files = {**package, "OEBPS/nav.xhtml": swapped.replace("TMP", "chapter-002.xhtml").encode()}
    assert any("does not follow the reading order" in f for f in faults(files))


def test_page_with_heading_missing_from_contents(package):
    files = edited(package, "OEBPS/nav.xhtml", '<li><a href="text/chapter-002.xhtml">Chapter II</a></li>', "")
    assert any(
        "chapter-002.xhtml has a heading but is not in the table of contents" in f for f in faults(files)
    )


# --------------------------------------------------------------------------- content


def test_missed_heading_is_a_book_fault():
    source, config = three_chapters(declared=2)
    audit = audit_content(clean_book(config, source))
    assert [(i.code, i.line) for i in audit.issues] == [("leftover", source.lines.index("CHAPTER III") + 1)]
    assert "looks like a heading the structure missed" in audit.issues[0].message


def test_gutenberg_text_and_transcriber_note():
    source = synthetic(
        "\n".join(
            [
                "",
                "CHAPTER I",
                "",
                "Story text that is long enough to count.",
                "",
                "Transcriber's Note: obvious typos were fixed.",
                "",
                "More of this file is available from Project Gutenberg.",
                "",
            ]
        )
    )
    config = make_config(source, structure={"chapters": [{"line": source.lines.index("CHAPTER I") + 1}]})
    audit = audit_content(clean_book(config, source))
    assert [i.code for i in audit.issues] == ["leftover"]
    assert "Project Gutenberg text is left" in audit.issues[0].message
    assert any("transcriber's note" in hint for hint in audit.hints)


def test_full_book_scale_hints():
    """What only a whole book shows: a chapter many times longer than the others (a missed
    heading inside it), and more indented passages than the reviewer is told about one by one."""
    sentence = "The keeper wrote the weather in the log and trimmed the wick once more."
    body: list[str] = []
    for numeral, paragraphs in (("I", 40), ("II", 1200), ("III", 40), ("IV", 40)):
        body += ["", f"CHAPTER {numeral}", ""]
        for k in range(paragraphs):
            body += [f"{sentence} ({k})", ""]
            if numeral == "I" and k % 4 == 1:  # 10 letters quoted in 50 paragraphs: not the book's style
                body += [
                    "  “I am well,” she wrote, and the sea is calm tonight,",
                    "  and so is the lamp.",
                    "",
                ]
    source = synthetic("\n".join(body))
    chapters = [{"line": source.lines.index(f"CHAPTER {n}") + 1} for n in ("I", "II", "III", "IV")]
    audit = audit_content(clean_book(make_config(source, structure={"chapters": chapters}), source), source)
    assert any("structure.chapters[1] has 1" in h and "× the median chapter" in h for h in audit.hints)
    assert "2 more indented passage(s) are printed as ordinary paragraphs" in audit.hints


def test_correct_books_have_no_content_faults(gods, verne):
    from gutenpub.analyse import draft_config

    for source in (gods, verne):
        config = draft_config(analyse(source))
        audit = audit_content(clean_book(config, source))
        assert audit.issues == [], [str(i) for i in audit.issues]


# --------------------------------------------------------------------------- loop and verdict


def test_gates_audit_without_epubcheck():
    source, config = three_chapters(declared=2)
    report = run_gates(config, source, epubcheck=False)
    assert any(i.code == "leftover" for i in report.issues)
    assert not report.pipeline_faults
    assert report.stats["words_in_body_matter"] > 0


def test_loop_fixes_audit_fault_rebuilds_and_reevaluates(tmp_path):
    """The audit finds a missed chapter; Claude adds it to book.yaml; the book is rebuilt,
    audited again and reviewed again, and the run converges."""
    source, missing = three_chapters(declared=2)
    _, complete = three_chapters(declared=3)
    complete = complete.model_copy(update={"source": missing.source})
    client = ScriptedClient(
        {
            "plan": [{"book_yaml": dump_config(missing), "notes": []}],
            "review": [NO_ISSUES],
            "patch": [{"book_yaml": dump_config(complete), "notes": ["added Chapter III"]}],
        }
    )
    book_dir = tmp_path / "three"
    book_dir.mkdir()
    outcome = run_loop(book_dir, source, analyse(source), missing, client=client, epubcheck=False)
    steps = [step for step, _ in client.prompts]
    assert steps == ["plan", "review", "patch", "review"]
    review = next(prompt for step, prompt in client.prompts if step == "review")
    assert "words in body matter" in review and "looks like a heading the structure missed" in review
    assert "CHAPTER III" in dict(client.prompts)["patch"]
    assert outcome.stop_reason == "converged"
    assert len(outcome.config.structure.works[0].chapters) == 3


def test_pipeline_faults_are_not_sent_to_claude_and_block_the_verdict(tmp_path, monkeypatch):
    from gutenpub import gates

    fault = GateIssue("package", "the package has no dc:language", "error")
    real = gates.check_package
    monkeypatch.setattr(gates, "check_package", lambda *a: (real(*a)[0] + [fault], real(*a)[1]))
    source, config = three_chapters()
    client = ScriptedClient(
        {"plan": [{"book_yaml": dump_config(config), "notes": []}], "review": [NO_ISSUES]}
    )
    book_dir = tmp_path / "three"
    book_dir.mkdir()
    outcome = run_loop(book_dir, source, analyse(source), config, client=client, epubcheck=False)
    assert [step for step, _ in client.prompts] == ["plan", "review"]  # reviewed, nothing to patch
    assert outcome.stop_reason == "converged" and outcome.remaining == []
    result = InitResult(book_dir, outcome.config, analyse(source), outcome.gates, True)
    assert result.verdict.startswith("NOT READY: gutenpub made a faulty EPUB")
    assert "gutenpub bug" in result.verdict


def test_verdict_ignores_pipeline_warnings(tmp_path):
    source, config = three_chapters()
    report = GateReport(issues=[GateIssue("package", 'no <meta name="cover">', "warning")])
    result = InitResult(tmp_path, config, analyse(source), report, True)
    assert result.verdict.startswith("READY")
