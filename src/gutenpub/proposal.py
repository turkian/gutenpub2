"""A book.yaml proposed by the LLM: parsed, its rules kept honest, its rule-made entries
rewritten when they must be, and validated against the source (design D3, change add-book-rules).

An invalid proposal becomes `invalid_patch` issues for the next iteration; the loop then keeps
the last valid book.yaml.
"""

from __future__ import annotations

from typing import Any

import yaml

from gutenpub.config import BookConfig, ConfigError, parse_config, parse_config_text
from gutenpub.issues import GateIssue
from gutenpub.materialise import needs_rewrite, rematerialise
from gutenpub.rules import Rules
from gutenpub.source import Source
from gutenpub.validation import validate_against_source, validate_rules


def parse_proposal(text: str) -> BookConfig:
    """A proposed book.yaml. A `builtin` rule entry that the proposal also overrides is left out:
    the LLM often adds the override and leaves the recorded built-in rule in place."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return parse_config_text(text)  # raises ConfigError with the YAML error
    rules = data.get("rules") if isinstance(data, dict) else None
    items = rules.get("items") if isinstance(rules, dict) else None
    if isinstance(rules, dict) and isinstance(items, list):
        entries = [i for i in items if isinstance(i, dict)]
        custom = {i.get("id") for i in entries if i.get("origin") != "builtin"}
        rules["items"] = [
            i for i in items if not (i in entries and i.get("origin") == "builtin" and i.get("id") in custom)
        ]
    return parse_config(data)


def keep_library_rules(config: BookConfig, current: BookConfig | None) -> BookConfig:
    """The proposal's rules, with the recorded built-in rules taken from the current book.yaml.

    The LLM copies book.yaml whole; a built-in pattern it retyped could drift unnoticed. It may
    only override a rule or add one, so `builtin` entries always come from the current file,
    and a proposal without `rules` keeps the current ones."""
    if current is None or current.rules is None:
        return config
    if config.rules is None:
        return config.model_copy(update={"rules": current.rules})
    custom = [item for item in config.rules.items if item.origin != "builtin"]
    replaced = {item.id for item in custom}
    library = [item for item in current.rules.items if item.origin == "builtin" and item.id not in replaced]
    data = config.to_yaml_data()
    data["rules"] = Rules(version=current.rules.version, items=[*custom, *library]).model_dump(
        mode="json", exclude_defaults=True
    )
    return parse_config(data)


def proposal(
    answer: dict[str, Any], source: Source, current: BookConfig | None = None
) -> tuple[BookConfig | None, list[GateIssue], list[str]]:
    """Parse and validate a book.yaml proposed by the LLM.

    When its rules differ from the current book.yaml's, or it lost entries the book's own rules
    made, every entry a rule made is rewritten from the rules' matches (materialise.py); the
    notes say what that replaced."""
    text = answer.get("book_yaml", "")
    notes: list[str] = []
    try:
        config = keep_library_rules(parse_proposal(text), current)
        if needs_rewrite(config, current):
            validate_rules(config, source)  # never run a pattern that failed its checks
            config, notes = rematerialise(config, source)
        validate_against_source(config, source)
    except ConfigError as error:
        return (
            None,
            [
                GateIssue("invalid_patch", f"the proposed book.yaml was rejected: {issue}", "error")
                for issue in error.issues
            ],
            [],
        )
    return config, [], [f"rules: {note}" for note in notes]
