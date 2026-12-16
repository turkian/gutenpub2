"""book.yaml schema and validation (spec: book-config)."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path

import pytest
import yaml

from gutenpub.config import (
    ConfigError,
    SourceMismatchError,
    dump_config,
    iter_nodes,
    json_schema,
    parse_config,
    parse_config_text,
)
from gutenpub.source import Source
from gutenpub.validation import load_book_config, validate_against_source

MINI = Path(__file__).parent / "fixtures" / "mini"


@pytest.fixture(scope="module")
def verne() -> Source:
    return Source.read(MINI / "verne-mini.txt")


def marker_line(source: Source, prefix: str) -> int:
    return next(i for i, line in enumerate(source.lines, 1) if line.startswith(prefix))


@pytest.fixture
def base(verne: Source) -> dict:
    """A valid flat-novel config for verne-mini.txt."""
    return {
        "source": {"file": "verne-mini.txt", "sha256": verne.sha256},
        "meta": {"title": "Voyage au centre de la Terre", "author": "Jules Verne", "language": "fr"},
        "body": {
            "start": marker_line(verne, "*** START OF") + 1,
            "end": marker_line(verne, "*** END OF") - 1,
        },
        "structure": {"chapters": [{"line": 58, "label": "I"}, {"line": 134, "label": "II"}]},
    }


def issue_paths(error: ConfigError) -> list[str]:
    return [issue.path for issue in error.issues]


# --------------------------------------------------------------------------- 2.1 schema


def test_valid_flat_novel_loads(base, verne):
    config = parse_config(base)
    validate_against_source(config, verne)
    assert config.meta.language == "fr"
    assert config.typography_profile == "fr"


def test_invalid_field_type_names_path(base):
    base["structure"] = {"works": "not a list"}
    with pytest.raises(ConfigError) as exc:
        parse_config(base)
    assert "structure.works" in issue_paths(exc.value)
    assert "valid list" in str(exc.value)


def test_unknown_key_rejected(base):
    base["meta"]["titel"] = "typo"
    with pytest.raises(ConfigError) as exc:
        parse_config(base)
    assert "meta.titel" in issue_paths(exc.value)


def test_missing_language(base):
    del base["meta"]["language"]
    with pytest.raises(ConfigError) as exc:
        parse_config(base)
    assert "meta.language" in issue_paths(exc.value)


def test_every_problem_reported_at_once(base):
    del base["meta"]["title"]
    base["body"]["start"] = 0
    with pytest.raises(ConfigError) as exc:
        parse_config(base)
    assert {"meta.title", "body.start"} <= set(issue_paths(exc.value))


def test_drop_without_reason(base):
    base["drop"] = [{"lines": [30, 40]}]
    with pytest.raises(ConfigError) as exc:
        parse_config(base)
    assert "drop.0.reason" in issue_paths(exc.value)


def test_drop_with_blank_reason(base):
    base["drop"] = [{"lines": [30, 40], "reason": "   "}]
    with pytest.raises(ConfigError):
        parse_config(base)


def test_invalid_yaml_text():
    with pytest.raises(ConfigError, match="not valid YAML"):
        parse_config_text("meta: [unclosed")


def test_dump_round_trip_keeps_shorthand(base):
    config = parse_config(base)
    text = dump_config(config, header="drafted by test\n\nsecond line")
    assert text.startswith("# drafted by test\n#\n# second line\n")
    data = yaml.safe_load(text)
    assert "works" not in data["structure"]
    assert data["structure"]["chapters"][0] == {"line": 58, "label": "I"}
    assert parse_config(data) == config


# --------------------------------------------------------------------------- 2.2 tree


def test_flat_novel_has_one_implicit_work(base):
    structure = parse_config(base).structure
    assert len(structure.works) == 1
    work = structure.works[0]
    assert work.implicit and work.title is None and work.parts == []
    assert [c.label for c in work.chapters] == ["I", "II"]


def test_novel_with_parts(base, verne):
    base["structure"] = {
        "parts": [
            {"line": 58, "title": "Part one", "chapters": [{"line": 69}]},
            {"line": 134, "title": "Part two", "chapters": [{"line": 137}]},
        ]
    }
    config = parse_config(base)
    validate_against_source(config, verne)
    work = config.structure.works[0]
    assert work.implicit
    assert [p.title for p in work.parts] == ["Part one", "Part two"]
    assert [[c.line for c in p.chapters] for p in work.parts] == [[69], [137]]
    assert [r.level for r in iter_nodes(config.structure)] == ["part", "chapter", "part", "chapter"]


def test_works_and_shorthand_conflict(base):
    base["structure"]["works"] = [{"title": "X", "line": 58}]
    with pytest.raises(ConfigError, match="either works"):
        parse_config(base)


def test_out_of_order_chapters(base, verne):
    base["structure"]["chapters"] = [{"line": 134, "label": "II"}, {"line": 58, "label": "I"}]
    config = parse_config(base)
    with pytest.raises(ConfigError) as exc:
        validate_against_source(config, verne)
    message = str(exc.value)
    assert "structure.chapters[1]" in message and "line 58" in message
    assert "structure.chapters[0] (line 134)" in message


def test_line_beyond_source(base, verne):
    base["structure"]["chapters"].append({"line": 99999, "label": "III"})
    config = parse_config(base)
    with pytest.raises(ConfigError) as exc:
        validate_against_source(config, verne)
    assert "structure.chapters[2]" in issue_paths(exc.value)
    assert "beyond the source" in str(exc.value)


def test_node_on_blank_line(base, verne):
    base["structure"]["chapters"][0]["line"] = 57
    with pytest.raises(ConfigError, match="blank"):
        validate_against_source(parse_config(base), verne)


def test_overlapping_blocks(base, verne):
    base["blocks"] = [{"lines": [60, 70]}, {"lines": [65, 75]}]
    with pytest.raises(ConfigError, match="overlap"):
        validate_against_source(parse_config(base), verne)


# --------------------------------------------------------------------------- 2.3 hash


def test_source_edited_after_init(tmp_path, base, verne):
    raw = (MINI / "verne-mini.txt").read_bytes()
    (tmp_path / "book.txt").write_bytes(raw)
    base["source"]["file"] = "book.txt"
    (tmp_path / "book.yaml").write_text(yaml.safe_dump(base), encoding="utf-8")
    _config, source = load_book_config(tmp_path)
    assert source.sha256 == verne.sha256

    (tmp_path / "book.txt").write_bytes(raw.replace(b"Lidenbrock", b"Lidenbrok", 1))
    with pytest.raises(SourceMismatchError, match="run `gutenpub init --force` again"):
        load_book_config(tmp_path)


def test_hash_ignores_bom_and_line_endings():
    assert Source.from_text("﻿a\r\nb\r\n").sha256 == Source.from_text("a\nb\n").sha256


# --------------------------------------------------------------------------- 2.4 regex


def test_pattern_does_not_compile(base, verne):
    base["drop"] = [{"pattern": "CHAPTER (", "reason": "test"}]
    with pytest.raises(ConfigError) as exc:
        validate_against_source(parse_config(base), verne)
    assert "drop[0].pattern" in issue_paths(exc.value)
    assert "does not compile" in str(exc.value)


def test_pattern_matches_nothing(base, verne):
    base["drop"] = [{"pattern": r"^ZZZ never here$", "reason": "test"}]
    with pytest.raises(ConfigError, match="unused"):
        validate_against_source(parse_config(base), verne)


def test_pattern_used_is_accepted(base, verne):
    base["drop"] = [{"pattern": r"^Editorial note:", "reason": "English editor's note"}]
    validate_against_source(parse_config(base), verne)


def test_pattern_too_slow(base, verne):
    slow = copy.deepcopy(base)
    slow["drop"] = [{"pattern": r"^(a|aa)+$", "reason": "test"}]
    # Feed the pattern a line that makes it backtrack exponentially.
    text = verne.text.replace("Jules Verne\n\nVOYAGE", "a" * 60 + "b\n\nVOYAGE", 1)
    source = Source.from_text(text)
    slow["source"]["sha256"] = source.sha256
    started = time.monotonic()
    with pytest.raises(ConfigError, match="too slow"):
        validate_against_source(parse_config(slow), source)
    assert time.monotonic() - started < 2


def test_pattern_too_long(base, verne):
    base["drop"] = [{"pattern": "a" * 500, "reason": "test"}]
    with pytest.raises(ConfigError, match="longer than"):
        validate_against_source(parse_config(base), verne)


def test_lines_and_pattern_exclusive(base):
    base["drop"] = [{"lines": [30, 31], "pattern": "x", "reason": "test"}]
    with pytest.raises(ConfigError, match="exactly one"):
        parse_config(base)


# --------------------------------------------------------------------------- 2.5 schema export


def test_json_schema_is_serialisable():
    schema = json_schema()
    assert schema["title"] == "BookConfig"
    json.dumps(schema)


def test_schema_command_prints_json():
    from typer.testing import CliRunner

    from gutenpub.cli import app

    result = CliRunner().invoke(app, ["schema"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["title"] == "BookConfig"


def test_documented_example_is_valid():
    doc = (Path(__file__).parents[1] / "docs" / "book-yaml.md").read_text(encoding="utf-8")
    example = doc.split("```yaml\n", 1)[1].split("```", 1)[0]
    config = parse_config_text(example)
    assert config.meta.title == "The Gods of Mars"
    assert [c.title for c in config.structure.works[0].chapters] == ["The Plant Men", "A Forest Battle"]
    assert config.structure.front[0].kind == "foreword"


# --------------------------------------------------------------------------- paths stay in the book folder


@pytest.mark.parametrize(
    "path", ["../other.txt", "texts/../../x.txt", "/etc/passwd", "C:\\x.txt", "\\x.txt", " "]
)
@pytest.mark.parametrize("where", ["source", "cover"])
def test_paths_cannot_leave_the_book_folder(base, path, where):
    if where == "source":
        base["source"]["file"] = path
    else:
        base["cover"] = {"mode": "image", "file": path}
    with pytest.raises(ConfigError) as exc:
        parse_config(base)
    assert f"{where}.file" in issue_paths(exc.value)


def test_relative_paths_inside_the_folder_are_kept(base):
    base["cover"] = {"mode": "image", "file": "cache/cover/01.jpg"}
    assert parse_config(base).cover.file == "cache/cover/01.jpg"


def test_missing_book_yaml_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_book_config(tmp_path)


def test_missing_source_is_a_config_error(base, tmp_path):
    (tmp_path / "book.yaml").write_text(yaml.safe_dump(base), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_book_config(tmp_path)
    assert issue_paths(exc.value) == ["source.file"]
