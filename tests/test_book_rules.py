"""Book rules (change add-book-rules): the Call of Cthulhu regression and the rule mechanism."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
import regex
import yaml

from conftest import FRENCH, IDOL, LAMPS, find_line, make_config, synthetic
from gutenpub.analyse import analyse, draft_config
from gutenpub.cleanup import clean_book
from gutenpub.config import ConfigError, dump_config, json_schema, parse_config, parse_config_text
from gutenpub.excerpts import review_excerpts
from gutenpub.headings import best_chapter_sequence, find_candidates
from gutenpub.init import init_book
from gutenpub.llm import ScriptedClient, render, system_prompt
from gutenpub.lookups import probe, show
from gutenpub.loop import run_loop
from gutenpub.materialise import needs_rewrite, rematerialise, rule_signature
from gutenpub.proposal import proposal
from gutenpub.rules import LIBRARY, RULES_VERSION, Rule, effective_rules
from gutenpub.source import Source
from gutenpub.validation import validate_against_source

# The hash of the built-in rules for each RULES_VERSION: a change to a built-in rule must bump it.
LIBRARY_HASHES = {1: "54262e65e086ecc4c8bdd0e4398a013620519f472bd0e9789fb73cc2523c0946"}
ITALIC_NUMBERED = r"^\s*_?(?P<num>\d{1,3})\.\s+(?P<title>.+?)_?\s*$"
NUMBERED_TITLE = r"^\s*(?P<num>\d{1,3})\.\s+(?P<title>\S.*?)\s*$"
UNDERLINED_CHAPTER = r"^\s*__(?P<word>Chapter) (?P<num>\d{1,3})__\s*$"

NO_ISSUES = {"issues": [], "answers": []}
HEADINGS = (
    "_1. The Horror in Clay._",
    "_2. The Tale of Inspector Legrasse._",
    "_3. The Madness from the Sea._",
)


@pytest.fixture
def idol(tmp_path):
    """books/the-idol-in-the-clay/ with its source and heuristic analysis."""
    book_dir = tmp_path / "books" / "the-idol-in-the-clay"
    book_dir.mkdir(parents=True)
    shutil.copyfile(IDOL, book_dir / "book.txt")
    source = Source.read(book_dir / "book.txt")
    return book_dir, source, analyse(source)


def heading_lines(source: Source) -> list[int]:
    return [find_line(source, h) for h in HEADINGS]


def answer(config, notes=()):
    return {"book_yaml": dump_config(config), "notes": list(notes), "dismissed": []}


def with_chapters(config, chapters):
    data = config.to_yaml_data()
    data.setdefault("structure", {})["chapters"] = chapters
    return parse_config(data)


# --------------------------------------------------------------------------- 1. the regression fixture


def test_library_rules_miss_the_italic_numbered_headings(idol):
    _, source, analysis = idol
    lines = heading_lines(source)
    start, end = analysis.body
    assert lines[1] > start + 59  # outside the "start of the body" excerpt of the plan
    found = {c.line for c in find_candidates(source, start, end)}
    assert not found & set(lines)
    assert analysis.chapters == []


def test_original_failure_now_fixed_by_a_lookup(idol):
    """The PG 68283 run: the plan anchors chapter 1 only and the review asks for chapters 2 and 3.
    The patch could not see their lines and left the issue open until the loop gave up. Now it
    probes for them and anchors both from the lines the probe returns."""
    book_dir, source, analysis = idol
    lines = heading_lines(source)
    one = with_chapters(
        draft_config(analysis), [{"line": lines[0], "label": "1", "title": "The Horror in Clay"}]
    )
    missing = {
        "issues": [
            {
                "line": lines[0],
                "problem": "Chapters 2 and 3 are missing from the contents.",
                "fix": "Add the '_2. ..._' and '_3. ..._' headings under structure.chapters.",
            }
        ],
        "answers": [],
    }
    looks_up = {**answer(one), "probes": [r"^\s*_[23]\. "], "show": []}
    three = with_chapters(
        one,
        [
            {"line": lines[0], "label": "1", "title": "The Horror in Clay"},
            {"line": lines[1], "label": "2", "title": "The Tale of Inspector Legrasse"},
            {"line": lines[2], "label": "3", "title": "The Madness from the Sea"},
        ],
    )
    client = ScriptedClient(
        {"plan": [answer(one)], "review": [missing, NO_ISSUES], "patch": [looks_up, answer(three)]}
    )
    outcome = run_loop(book_dir, source, analysis, draft_config(analysis), client=client, epubcheck=False)
    patch_prompts = [p for step, p in client.prompts if step == "patch"]
    assert f": 2 matching line(s): {lines[1]}, {lines[2]}" in patch_prompts[1]
    assert [c.line for c in outcome.config.structure.works[0].chapters] == lines
    assert not any("Chapters 2 and 3 are missing" in r for r in outcome.remaining)


# --------------------------------------------------------------------------- 2. the rule library


def library_hash(rules) -> str:
    data = [[r.id, r.kind, r.pattern, r.level, r.block, r.isolated] for r in rules]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def test_library_lists_rules_by_id():
    rules = {r.id: r for r in LIBRARY}
    assert set(rules) >= {
        "heading.chapter_word",
        "heading.part_word",
        "heading.roman_alone",
        "heading.number_alone",
    }
    assert all(r.kind == "heading" and r.pattern and r.origin == "builtin" for r in rules.values())
    assert rules["heading.part_word"].level == "part"


def test_rules_version_bumped_on_change():
    assert library_hash(LIBRARY) == LIBRARY_HASHES[RULES_VERSION], (
        "a built-in rule changed: bump RULES_VERSION and add its hash to LIBRARY_HASHES"
    )
    changed = (*LIBRARY[:-1], Rule(LIBRARY[-1].id, "heading", r"^\s*(?P<num>\d{1,4})\.?\s*$"))
    assert library_hash(changed) != LIBRARY_HASHES[RULES_VERSION]


def test_override_a_builtin_rule(idol):
    _, source, analysis = idol
    override = Rule("heading.number_alone", "heading", ITALIC_NUMBERED, origin="override", reason="italic")
    rules = effective_rules([override])
    assert next(r for r in rules if r.id == "heading.number_alone").pattern == ITALIC_NUMBERED
    candidates = find_candidates(source, *analysis.body, rules)
    chosen = best_chapter_sequence(candidates)
    assert [c.line for c in chosen] == heading_lines(source)
    assert {(c.kind, c.rule, c.custom) for c in chosen} == {("number", "heading.number_alone", True)}
    assert [c.inline_title for c in chosen] == [h.strip("_.").split(". ", 1)[1] for h in HEADINGS]


def test_override_keeps_the_blank_line_check():
    override = Rule("heading.number_alone", "heading", ITALIC_NUMBERED, origin="override", reason="x")
    rule = next(r for r in effective_rules([override]) if r.id == override.id)
    assert rule.isolated and rule.origin == "override"


def test_mixed_heading_forms_in_one_book():
    source = Source.read(LAMPS)
    start, end = analyse(source).body
    rules = effective_rules(
        [
            Rule("heading.numbered_title", "heading", NUMBERED_TITLE, origin="added", reason="1. Title"),
            Rule("heading.underlined", "heading", UNDERLINED_CHAPTER, origin="added", reason="__Chapter N__"),
        ]
    )
    chosen = best_chapter_sequence(find_candidates(source, start, end, rules))
    assert [c.number for c in chosen] == [1, 2, 3, 4]
    assert [c.line for c in chosen] == [
        find_line(source, p) for p in ("1. The", "2. a chapter", "__Chapter 3", "__Chapter 4")
    ]
    assert [c.rule for c in chosen] == ["heading.numbered_title"] * 2 + ["heading.underlined"] * 2


# --------------------------------------------------------------------------- 3. book.yaml rules


def rule_entry(rule_id, pattern, origin="added", **extra):
    kind = rule_id.split(".")[0]
    entry = {"id": rule_id, "kind": kind, "origin": origin, "pattern": pattern}
    if origin != "builtin":
        entry["reason"] = "test"
    return {**entry, **extra}


def config_with(source, items, **sections):
    return make_config(source, rules={"version": RULES_VERSION, "items": items}, **sections)


def test_existing_book_yaml_without_rules_is_unchanged():
    source = Source.read(LAMPS)
    config = make_config(source)
    validate_against_source(config, source)
    assert config.rules is None and config.book_rules() == []
    assert "rules" not in dump_config(config)


def test_unknown_origin():
    with pytest.raises(ConfigError, match="origin") as error:
        config_with(Source.read(LAMPS), [rule_entry("heading.x", "^x$", origin="custom")])
    assert "rules.items.0.origin" in str(error.value)


def test_added_rule_without_reason():
    entry = rule_entry("heading.numbered_title", NUMBERED_TITLE)
    del entry["reason"]
    with pytest.raises(ConfigError, match=r"heading\.numbered_title: an added rule needs a reason"):
        config_with(Source.read(LAMPS), [entry])


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (rule_entry("heading.roman_alone", "^x$"), "use origin override"),
        (rule_entry("heading.invented", "^x$", origin="override"), "use origin added"),
        (rule_entry("drop.note", "^x$", kind="heading"), "must start with its kind"),
        (rule_entry("block.song", "^x$"), "`block` is required"),
        (rule_entry("heading.part_word", "^x$", origin="override", level="chapter"), "keeps the library"),
    ],
)
def test_rule_entry_consistency(entry, message):
    with pytest.raises(ConfigError, match=message):
        config_with(Source.read(LAMPS), [entry])


def test_duplicate_rule_ids():
    entry = rule_entry("heading.numbered_title", NUMBERED_TITLE)
    with pytest.raises(ConfigError, match="unique"):
        config_with(Source.read(LAMPS), [entry, entry])


def test_heading_rule_without_number_group():
    source = Source.read(LAMPS)
    config = config_with(source, [rule_entry("heading.underlined", r"^__Chapter \d+__$")])
    with pytest.raises(ConfigError, match=r"heading\.underlined: a heading rule must capture its number"):
        validate_against_source(config, source)


def test_unused_builtin_rule_is_recorded_with_zero_matches():
    source = Source.read(LAMPS)
    part = next(r for r in LIBRARY if r.id == "heading.part_word")
    config = config_with(source, [rule_entry(part.id, part.pattern, origin="builtin", matches=0)])
    validate_against_source(config, source)
    assert "matches: 0" in dump_config(config)


def test_unused_added_rule():
    source = Source.read(LAMPS)
    config = config_with(source, [rule_entry("heading.never", r"^NEVER (?P<num>\d+)$")])
    with pytest.raises(ConfigError, match=r"heading\.never: .* is unused"):
        validate_against_source(config, source)


def test_slow_rule_pattern():
    text = Source.read(LAMPS).text.replace("THE END", "a" * 60 + "b", 1)
    source = Source.from_text(text)
    config = config_with(source, [rule_entry("drop.slow", r"^(a|aa)+$", reason="test")])
    started = time.monotonic()
    with pytest.raises(ConfigError, match=r"drop\.slow: .*too slow.* on line \d+"):
        validate_against_source(config, source)
    assert time.monotonic() - started < 2


def test_provenance_names_a_missing_rule():
    source = Source.read(LAMPS)
    first = find_line(source, "1. The")
    with pytest.raises(ConfigError, match=r"structure.chapters\[0\]: rule 'heading.italic_number' is not in"):
        make_config(source, structure={"chapters": [{"line": first, "rule": "heading.italic_number"}]})


def test_provenance_on_entries():
    source = Source.read(LAMPS)
    first = find_line(source, "1. The")
    config = config_with(
        source,
        [rule_entry("heading.numbered_title", NUMBERED_TITLE)],
        structure={"chapters": [{"line": first, "rule": "heading.numbered_title"}, {"line": first + 12}]},
        drop=[{"lines": [first + 2, first + 2], "reason": "test", "rule": "heading.number_alone"}],
    )
    validate_against_source(config, source)
    chapters = config.structure.works[0].chapters
    assert chapters[0].rule == "heading.numbered_title" and chapters[1].rule is None
    assert config.book_rules()[0].origin == "added"


def test_long_builtin_rule_but_not_a_long_added_one():
    source = Source.read(LAMPS)
    chapter = next(r for r in LIBRARY if r.id == "heading.chapter_word")
    assert len(chapter.pattern) > 200
    validate_against_source(
        config_with(source, [rule_entry(chapter.id, chapter.pattern, origin="builtin")]), source
    )
    long_added = rule_entry("heading.long", NUMBERED_TITLE + "|" + "x" * 200)
    with pytest.raises(ConfigError, match=r"heading\.long: .*longer than"):
        validate_against_source(config_with(source, [long_added]), source)


def test_documented_rules_example_is_valid():
    doc = (Path(__file__).parents[1] / "docs" / "book-yaml.md").read_text(encoding="utf-8")
    example = doc.split("```yaml\n", 1)[1].split("```", 1)[0]
    rules = doc.split("### Rules", 1)[1].split("```yaml\n", 1)[1].split("```", 1)[0]
    config = parse_config_text(example + rules)
    assert config.rules is not None
    assert [(r.id, r.origin) for r in config.rules.items] == [
        ("heading.number_alone", "override"),
        ("drop.page_number", "added"),
        ("heading.roman_alone", "builtin"),
    ]
    assert regex.compile(config.rules.items[0].pattern).match(HEADINGS[1])


def test_schema_lists_rules():
    schema = json_schema()
    assert "rules" in schema["properties"]
    assert {"RuleEntry", "Rules"} <= set(schema["$defs"])
    assert "rule" in schema["$defs"]["Chapter"]["properties"]


# --------------------------------------------------------------------------- 4. rules applied in init

OVERRIDE = Rule(
    "heading.number_alone", "heading", ITALIC_NUMBERED, origin="override", reason="italic headings"
)


def test_chapters_materialised_from_a_rule(idol):
    _, source, _ = idol
    analysis = analyse(source, [OVERRIDE])
    config = draft_config(analysis)
    validate_against_source(config, source)
    chapters = config.structure.works[0].chapters
    assert [c.line for c in chapters] == heading_lines(source)
    assert [c.label for c in chapters] == ["1", "2", "3"]
    assert [c.title for c in chapters] == [
        "The Horror in Clay",
        "The Tale of Inspector Legrasse",
        "The Madness from the Sea",
    ]
    assert {c.rule for c in chapters} == {"heading.number_alone"}
    items = {i.id: i for i in config.rules.items}
    assert config.rules.version == RULES_VERSION
    assert (items["heading.number_alone"].origin, items["heading.number_alone"].matches) == ("override", 3)
    assert items["heading.roman_alone"].matches == 0 and items["heading.roman_alone"].origin == "builtin"


def test_drop_and_block_rules_become_tagged_runs():
    source = Source.read(LAMPS)
    end = find_line(source, "THE END")
    rules = [
        Rule("drop.the_end", "drop", r"^THE END$", origin="added", reason="end mark"),
        Rule(
            "block.lamp_lines",
            "block",
            r"^(She hung|boats saw)",
            block="quote",
            origin="added",
            reason="test",
        ),
    ]
    config = draft_config(analyse(source, rules))
    validate_against_source(config, source)
    tagged = [(d.lines, d.reason, d.rule) for d in config.drop if d.rule]
    assert tagged == [((end, end), "end mark", "drop.the_end")]
    hung = find_line(source, "She hung")
    assert [(b.lines, b.kind) for b in config.blocks if b.rule == "block.lamp_lines"] == [
        ((hung, hung + 1), "quote")
    ]


def test_build_ignores_rules(tmp_path, idol):
    from gutenpub.build import build_book

    book_dir, source, _ = idol
    config = draft_config(analyse(source, [OVERRIDE]))
    (book_dir / "book.yaml").write_text(dump_config(config), encoding="utf-8")
    when = datetime(2026, 1, 1, tzinfo=UTC)
    first = build_book(book_dir, tmp_path / "a", check=False, modified=when)
    edited = dump_config(config).replace(ITALIC_NUMBERED, r"^\s*_(?P<num>\d)\.")
    assert edited != dump_config(config)
    (book_dir / "book.yaml").write_text(edited, encoding="utf-8")
    second = build_book(book_dir, tmp_path / "b", check=False, modified=when)
    assert first.epub.read_bytes() == second.epub.read_bytes()


def with_rule_pattern(config, rule_id, pattern):
    data = config.to_yaml_data()
    for item in data["rules"]["items"]:
        if item["id"] == rule_id:
            item["pattern"] = pattern
    return parse_config(data)


FIRST_TWO = r"^\s*_?(?P<num>[12])\.\s+(?P<title>.+?)_?\s*$"


def test_override_replaces_its_chapters(idol):
    _, source, _ = idol
    lines = heading_lines(source)
    narrow = Rule("heading.number_alone", "heading", FIRST_TWO, origin="override", reason="italic")
    config = draft_config(analyse(source, [narrow]))
    assert [c.line for c in config.structure.works[0].chapters] == lines[:2]
    data = config.to_yaml_data()
    data["structure"]["chapters"][0]["title"] = "The Horror in the Clay"  # corrected by hand
    config = with_rule_pattern(parse_config(data), "heading.number_alone", ITALIC_NUMBERED)
    assert rule_signature(config) != rule_signature(draft_config(analyse(source, [narrow])))
    rewritten, notes = rematerialise(config, source)
    validate_against_source(rewritten, source)
    chapters = rewritten.structure.works[0].chapters
    assert [c.line for c in chapters] == lines
    assert {c.rule for c in chapters} == {"heading.number_alone"}
    assert chapters[0].title == "The Horror in the Clay" and chapters[2].title == "The Madness from the Sea"
    assert next(i for i in rewritten.rules.items if i.id == "heading.number_alone").matches == 3
    assert notes == []


def test_hand_written_node_kept(idol):
    _, source, _ = idol
    lines = heading_lines(source)
    epilogue = find_line(source, "I have the notebook still")
    data = draft_config(analyse(source)).to_yaml_data()
    data["structure"] = {
        "chapters": [{"line": lines[0], "label": "1", "title": "The Horror in Clay"}],
        "back": [{"line": epilogue, "kind": "epilogue", "title": "Afterword"}],
    }
    config = parse_config(data)
    data["rules"]["items"].insert(0, {**rule_entry("heading.italic_numbered", ITALIC_NUMBERED)})
    rewritten, notes = rematerialise(parse_config(data), source)
    validate_against_source(rewritten, source)
    assert [(s.line, s.title) for s in rewritten.structure.back] == [(epilogue, "Afterword")]
    chapters = rewritten.structure.works[0].chapters
    assert [(c.line, c.rule) for c in chapters] == [(n, "heading.italic_numbered") for n in lines]
    assert chapters[0].title == "The Horror in Clay"
    assert notes == [
        f"a chapter written without a rule at line {lines[0]} was replaced by the heading a rule found there"
    ]
    assert config.structure.back  # the original is untouched


def test_rule_blocks_replace_overlapping_hand_blocks():
    source = Source.read(LAMPS)
    hung = find_line(source, "She hung")
    config = make_config(source, blocks=[{"lines": [hung, hung + 3], "kind": "verse"}])
    data = config.to_yaml_data()
    data["rules"] = {
        "version": RULES_VERSION,
        "items": [rule_entry("block.lamp_lines", r"^(She hung|boats saw)", block="quote")],
    }
    rewritten, notes = rematerialise(parse_config(data), source)
    assert [(b.lines, b.kind, b.rule) for b in rewritten.blocks] == [
        ((hung, hung + 1), "quote", "block.lamp_lines")
    ]
    assert notes == [f"the block at lines {hung}-{hung + 3} was replaced by a rule's block"]


def test_parts_from_a_part_rule():
    body = "\n".join(
        line
        for n in (1, 2)
        for line in (f"BOOK {n}", "", *(x for c in (1, 2) for x in (f"{c}. Ch {n}{c}", "", "Text here.", "")))
    )
    source = synthetic("\n\n" + body)
    config = make_config(source)
    data = config.to_yaml_data()
    data["rules"] = {
        "version": RULES_VERSION,
        "items": [rule_entry("heading.numbered_title", NUMBERED_TITLE)],
    }
    rewritten, _ = rematerialise(parse_config(data), source)
    validate_against_source(rewritten, source)
    parts = rewritten.structure.works[0].parts
    assert [(p.label, p.rule) for p in parts] == [
        ("Book 1", "heading.part_word"),
        ("Book 2", "heading.part_word"),
    ]
    assert [[c.title for c in p.chapters] for p in parts] == [["Ch 11", "Ch 12"], ["Ch 21", "Ch 22"]]


# --------------------------------------------------------------------------- 4.3 re-init and refresh

DEAD_ROMAN = r"^\s*(?P<num>ZZZ)\s*$"


@pytest.fixture
def library_v2(monkeypatch):
    """A later library: `heading.roman_alone` changed (it now finds nothing), version 2."""
    from gutenpub import analyse as analyse_module
    from gutenpub import init as init_module
    from gutenpub import rules as rules_module

    library = tuple(
        Rule(r.id, r.kind, DEAD_ROMAN, r.level, r.block, isolated=r.isolated)
        if r.id == "heading.roman_alone"
        else r
        for r in rules_module.LIBRARY
    )
    monkeypatch.setattr(rules_module, "LIBRARY", library)
    for module in (rules_module, analyse_module, init_module):
        monkeypatch.setattr(module, "RULES_VERSION", 2)


def init_french(tmp_path, **options):
    return init_book(FRENCH, tmp_path, use_llm=False, epubcheck=False, cover=False, force=True, **options)


def chapter_lines(result):
    return [c.line for c in result.config.structure.works[0].chapters]


def roman(result):
    return next(i for i in result.config.rules.items if i.id == "heading.roman_alone")


def test_re_init_after_a_library_change(tmp_path, request):
    first = init_french(tmp_path)
    assert len(chapter_lines(first)) >= 2 and roman(first).matches > 0
    request.getfixturevalue("library_v2")
    again = init_french(tmp_path)
    assert chapter_lines(again) == chapter_lines(first)
    assert roman(again).pattern == roman(first).pattern and again.config.rules.version == 1
    assert any("older than the library (version 1 < 2)" in line for line in again.summary)


def test_refresh_to_the_library(tmp_path, request):
    first = init_french(tmp_path)
    path = first.book_dir / "book.yaml"
    data = yaml.safe_load(path.read_text())
    data["rules"]["items"].insert(
        0, rule_entry("drop.editor_note", r"^Note de l.éditeur", reason="the editor's note")
    )
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    request.getfixturevalue("library_v2")
    refreshed = init_french(tmp_path, refresh_rules=True)
    assert roman(refreshed).pattern == DEAD_ROMAN and refreshed.config.rules.version == 2
    assert chapter_lines(refreshed) == []  # the new library no longer finds the lone numerals
    assert [i.id for i in refreshed.config.rules.items if i.origin == "added"] == ["drop.editor_note"]
    assert "rules: refreshed to library version 2" in refreshed.summary


def test_recorded_rules_that_no_longer_fit_fall_back_to_the_library(tmp_path):
    first = init_french(tmp_path)
    path = first.book_dir / "book.yaml"
    data = yaml.safe_load(path.read_text())
    data["rules"]["items"].insert(0, rule_entry("drop.gone", r"^NOT IN THIS BOOK$", reason="test"))
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    again = init_french(tmp_path)
    assert chapter_lines(again) == chapter_lines(first)
    assert not any(i.id == "drop.gone" for i in again.config.rules.items)
    assert any("do not fit" in line and "drop.gone" in line for line in again.summary)


# --------------------------------------------------------------------------- 5. rules and lookups in the loop


def with_rules(config, *entries):
    data = config.to_yaml_data()
    data["rules"]["items"] = [*entries, *data["rules"]["items"]]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def missing_chapters(line):
    return {
        "issues": [{"line": line, "problem": "Chapters 2 and 3 are missing.", "fix": "add them"}],
        "answers": [],
    }


def test_rule_added_in_a_patch(idol):
    book_dir, source, analysis = idol
    draft = draft_config(analysis)
    rule = rule_entry(
        "heading.italic_numbered", ITALIC_NUMBERED, reason="centred italic '_N. Title._' headings"
    )
    patch = {"book_yaml": with_rules(draft, rule), "notes": ["added a heading rule"], "dismissed": []}
    client = ScriptedClient(
        {
            "plan": [answer(draft)],
            "review": [missing_chapters(heading_lines(source)[0]), NO_ISSUES],
            "patch": [patch],
        }
    )
    outcome = run_loop(book_dir, source, analysis, draft, client=client, epubcheck=False, max_iterations=2)
    assert outcome.iterations == 2
    assert [c.line for c in outcome.config.structure.works[0].chapters] == heading_lines(source)
    second = yaml.safe_load((book_dir / ".init" / "iter-02" / "book.yaml").read_text())
    assert [(c["line"], c["rule"]) for c in second["structure"]["chapters"]] == [
        (n, "heading.italic_numbered") for n in heading_lines(source)
    ]
    assert second["rules"]["items"][0]["matches"] == 3


def test_invalid_rule_keeps_the_previous_book_yaml(idol):
    book_dir, source, analysis = idol
    draft = draft_config(analysis)
    bad = {
        "book_yaml": with_rules(draft, rule_entry("heading.broken", "CHAPTER (")),
        "notes": [],
        "dismissed": [],
    }
    client = ScriptedClient(
        {"plan": [answer(draft)], "review": [missing_chapters(0), NO_ISSUES], "patch": [bad, answer(draft)]}
    )
    outcome = run_loop(book_dir, source, analysis, draft, client=client, epubcheck=False, max_iterations=2)
    issues = json.loads((book_dir / ".init" / "iter-02" / "issues.json").read_text())
    assert any(i["code"] == "invalid_patch" and "heading.broken" in i["message"] for i in issues)
    assert outcome.config == draft


def test_builtin_rules_cannot_be_retyped(idol):
    _, source, analysis = idol
    draft = draft_config(analysis)
    data = draft.to_yaml_data()
    roman = next(i for i in data["rules"]["items"] if i["id"] == "heading.roman_alone")
    roman["pattern"] = r"^\s*(?P<num>[IVX]+)\s*$"  # retyped while copying the file
    config, issues, _ = proposal({"book_yaml": yaml.safe_dump(data)}, source, draft)
    assert issues == [] and config.rules == draft.rules
    data.pop("rules")
    config, _, _ = proposal({"book_yaml": yaml.safe_dump(data)}, source, draft)
    assert config.rules == draft.rules


# --------------------------------------------------------------------------- 5.2 lookups


def test_probe_locates_missing_headings(idol):
    _, source, analysis = idol
    text = probe(r"^\s*_\d+\. .+_\s*$", source, *analysis.body)
    lines = heading_lines(source)
    assert text.startswith(
        f"### probe {r'^\s*_\d+\. .+_\s*$'!r}: 3 matching line(s): {', '.join(map(str, lines))}"
    )
    for n, heading in zip(lines, HEADINGS, strict=True):
        assert f"{n:>6}| " in text and heading in text


def test_probe_with_too_many_matches():
    source = synthetic("\n".join(f"line {n}" for n in range(900)))
    start, end = analyse(source).body
    text = probe(r"^line \d+$", source, start, end)
    assert ": 900 matching line(s): " in text and "(first 40 shown)" in text
    assert text.count("| line ") == 40 + 2  # each match, and the context around the run


def test_probe_errors_are_answers_not_failures(idol):
    _, source, analysis = idol
    assert "does not compile" in probe("CHAPTER (", source, *analysis.body)
    assert "no line of the body" in probe("^NEVER$", source, *analysis.body)
    assert "longer than 200" in probe("x" * 201, source, *analysis.body)
    slow = Source.from_text(source.text.replace("I have the notebook still.", "a" * 60 + "b\n", 1))
    assert "too slow" in probe(r"^(a|aa)+$", slow, 1, slow.line_count)


def test_span_requested_and_span_over_budget(idol):
    _, source, _ = idol
    text = show([(30, 35)], source)
    assert text.startswith("### lines 30-35\n") and f"{33:>6}| " in text
    long = Source.from_text("x\n" * 1000)
    big = show([(1, 5000)], long)
    assert big.startswith("### lines 1-400 (cut short at line 400: the budget is 400 lines a round)")
    assert len([line for line in big.splitlines() if "| " in line]) == 400
    over = show([(1, 400), (401, 410)], Source.from_text("x\n" * 1000))
    assert "### lines 1-400\n" in over and "401-410: not shown, the budget of 400 lines is used up" in over


def test_review_probes_then_answers(idol):
    book_dir, source, analysis = idol
    draft = draft_config(analysis)
    asks = {**NO_ISSUES, "probes": [r"^\s*_\d+\. .+_\s*$"], "show": [{"first": 30, "last": 32}]}
    client = ScriptedClient({"plan": [answer(draft)], "review": [asks, NO_ISSUES]})
    outcome = run_loop(book_dir, source, analysis, draft, client=client, epubcheck=False)
    assert [step for step, _ in client.prompts] == ["plan", "review", "review"]
    follow = client.prompts[2][1]
    assert "## Results of your lookups" in follow and ": 3 matching line(s): " in follow
    assert "### lines 30-32" in follow and "1 round(s) left" in follow
    assert outcome.usage.calls == 3 and outcome.stop_reason == "converged"


def test_lookup_rounds_are_capped(idol):
    book_dir, source, analysis = idol
    draft = draft_config(analysis)
    asks = {**NO_ISSUES, "probes": ["^x"]}
    client = ScriptedClient({"plan": [answer(draft)], "review": [asks, asks, asks]})
    run_loop(book_dir, source, analysis, draft, client=client, epubcheck=False, max_iterations=1)
    assert [step for step, _ in client.prompts] == ["plan", "review", "review", "review"]
    assert "No lookups are left" in client.prompts[-1][1]


# --------------------------------------------------------------------------- 5.3 what the review sees


def test_rule_matches_shown_to_the_review(idol):
    _, source, analysis = idol
    rule = Rule(
        "heading.italic_numbered", "heading", ITALIC_NUMBERED, origin="added", reason="italic headings"
    )
    config = draft_config(analyse(source, [rule]))
    text = review_excerpts(config, clean_book(config, source), source, analysis)
    section = text.split("### rule heading.italic_numbered (added) and the lines it matched\n", 1)[1]
    section = section.split("###", 1)[0]
    assert "reason: italic headings" in section and "3 matching line(s):" in section
    for n, heading in zip(heading_lines(source), HEADINGS, strict=True):
        assert f"{n:>6}| " in section and heading in section
    assert text.index("and the lines it matched") < text.index("### start of the body")


def test_override_loses_matches(tmp_path):
    source = Source.read(FRENCH)
    draft = draft_config(analyse(source))
    roman = [c.line for c in draft.structure.works[0].chapters]
    assert len(roman) > 2
    narrow = rule_entry("heading.roman_alone", r"^\s*(?P<num>I{1,2})\s*$", origin="override", reason="test")
    planned = {"book_yaml": with_rules(draft, narrow), "notes": [], "dismissed": []}
    client = ScriptedClient({"plan": [planned], "review": [NO_ISSUES]})
    result = init_book(FRENCH, tmp_path, client=client, epubcheck=False, cover=False)
    hint = f"line {roman[2]}: rule heading.roman_alone (override) matches 2 line(s) where the built-in"
    assert any(h.startswith(hint) for h in result.gates.hints)
    assert result.verdict.startswith("REVIEW NEEDED")
    assert any("hint the review did not answer" in r and "heading.roman_alone" in r for r in result.remaining)


def test_prompts_explain_rules_and_lookups():
    system = system_prompt()
    assert "Use only line numbers you have seen" in system and "Never guess one" in system
    for name in ("plan", "patch", "review"):
        text = render(name)
        assert "probe" in text and "rule" in text, name
    for word in ("`probes`", "`show`", "`rules`", "origin: added", "origin: override", "(?P<num>...)"):
        assert word in system, word


def test_stale_proposal_keeps_the_entries_of_the_books_rules(idol):
    _, source, analysis = idol
    rule = Rule("heading.italic_numbered", "heading", ITALIC_NUMBERED, origin="added", reason="italic")
    current = draft_config(analyse(source, [rule]))
    stale = with_chapters(current, [])  # an older copy of book.yaml, before the rule's chapters
    assert needs_rewrite(stale, current) and not needs_rewrite(current, current)
    config, issues, _ = proposal(answer(stale), source, current)
    assert issues == [] and [c.line for c in config.structure.works[0].chapters] == heading_lines(source)
    builtin_only = draft_config(analysis)
    assert not needs_rewrite(
        with_chapters(builtin_only, []), builtin_only
    )  # Claude may delete a false heading


# --------------------------------------------------------------------------- 6. the regression, end to end

PROBE_HEADINGS = r"^\s*_\d+\. .+_\s*$"


def test_numbered_italic_headings_found(tmp_path):
    """The Call of Cthulhu regression: probe for the heading form, add a rule, patch."""
    source = Source.read(IDOL)
    draft = draft_config(analyse(source))
    lines = heading_lines(source)
    rule = rule_entry(
        "heading.italic_numbered",
        r"^\s*_(?P<num>\d{1,3})\.\s+(?P<title>.+?)\._\s*$",
        reason="centred italic '_N. Title._' headings",
    )
    probes = {**answer(draft), "probes": [PROBE_HEADINGS], "show": []}
    fixed = {
        **answer(draft),
        "book_yaml": with_rules(draft, rule),
        "notes": ["added heading.italic_numbered"],
    }
    dismiss = {
        **fixed,
        "dismissed": [
            {"code": "unplaced_text", "line": 21, "reason": "the epigraph stands before chapter 1"}
        ],
    }
    client = ScriptedClient(
        {
            "plan": [answer(draft)],
            "review": [missing_chapters(lines[0]), NO_ISSUES],
            "patch": [probes, fixed, dismiss],
        }
    )
    result = init_book(IDOL, tmp_path, client=client, epubcheck=False, cover=False)
    chapters = result.config.structure.works[0].chapters
    assert [(c.line, c.label, c.title) for c in chapters] == [
        (lines[0], "1", "The Horror in Clay"),
        (lines[1], "2", "The Tale of Inspector Legrasse"),
        (lines[2], "3", "The Madness from the Sea"),
    ]
    assert {c.rule for c in chapters} == {"heading.italic_numbered"}
    assert not any("missing" in r for r in result.remaining)
    assert result.verdict.startswith("READY")
    written = (result.book_dir / "book.yaml").read_text()
    assert "id: heading.italic_numbered" in written and "matches: 3" in written
    first_patch = next(p for step, p in client.prompts if step == "patch")
    assert "Chapters 2 and 3 are missing" in first_patch
