"""Turning a book's rules into line-anchored book.yaml entries (change add-book-rules, design R3).

When the rule set of a book.yaml changes, every entry a rule produced (it names the rule in
its `rule` field) is replaced by the new rule set's matches. Entries without `rule` were
written by hand or by Claude and are kept, unless a rule's match lands on the same line: then
the rule wins and a note says so. A heading rewritten on the line it had keeps its label,
title and heading_lines, which Claude or the user may have corrected. `build` never runs this:
it reads the line numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from gutenpub.config import (
    Block,
    BookConfig,
    Chapter,
    Drop,
    Part,
    Section,
    Structure,
    Work,
    iter_nodes,
    parse_config,
)
from gutenpub.headings import (
    Candidate,
    HeadingGuess,
    best_chapter_sequence,
    chapters_between,
    find_candidates,
    heading_from,
    longest_sequence,
)
from gutenpub.rules import RULES_VERSION, Rule, effective_rules, overlaps, recorded, rule_spans
from gutenpub.source import Source

Signature = tuple[tuple[str, str, str, str, str | None], ...]


def rule_signature(config: BookConfig) -> Signature:
    """What the rules of a book.yaml select: two configs with the same signature find the same lines."""
    return tuple((r.id, r.kind, r.pattern, r.level, r.block) for r in effective_rules(config.book_rules()))


def custom_entries(config: BookConfig) -> frozenset[tuple[str, int, str]]:
    """The entries made by the rules written for this book (overrides and additions), by line.

    A proposal that lost some of them (an older copy of book.yaml) is rewritten from the rules
    even though the rules did not change: an entry follows its rule, and a match is removed by
    changing the rule."""
    custom = {item.id for item in (config.rules.items if config.rules else []) if item.origin != "builtin"}
    if not custom:
        return frozenset()
    entries = {
        ("heading", ref.line, ref.node.rule)
        for ref in iter_nodes(config.structure)
        if not isinstance(ref.node, Work)
    }
    entries |= {("drop", d.lines[0], d.rule) for d in config.drop if d.lines}
    entries |= {("block", b.lines[0], b.rule) for b in config.blocks}
    return frozenset((kind, line, rule) for kind, line, rule in entries if rule in custom)


def needs_rewrite(proposed: BookConfig, current: BookConfig | None) -> bool:
    """Whether a proposal's rule-made entries must be rewritten from its rules."""
    if current is None or rule_signature(proposed) != rule_signature(current):
        return True
    return custom_entries(proposed) != custom_entries(current)


@dataclass
class _Merge:
    """The rewrite of one book.yaml: its old headings by line, and the notes for Claude."""

    config: BookConfig
    rules: list[Rule]
    old: dict[int, Chapter | Part] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    taken: set[int] = field(default_factory=set)  # lines a rule made into a heading

    def node[N: (Chapter, Part)](self, guess: HeadingGuess, kind: type[N]) -> N:
        """A heading node from a rule's match, keeping what an earlier node on that line said."""
        self.taken.add(guess.line)
        before = self.old.get(guess.line)
        if before is not None:
            return kind(
                line=guess.line,
                heading_lines=before.heading_lines,
                label=before.label,
                title=before.title,
                rule=guess.rule,
            )
        return kind(
            line=guess.line,
            heading_lines=guess.heading_lines,
            label=guess.label,
            title=guess.title,
            rule=guess.rule,
        )

    def kept(self, node: Chapter | Part | Section, where: str) -> bool:
        """An entry without `rule` stays, unless a rule made a heading of its line."""
        if node.line in self.taken:
            self.notes.append(f"{where} at line {node.line} was replaced by the heading a rule found there")
            return False
        return True


def _candidates(config: BookConfig, source: Source, rules: list[Rule]) -> list[Candidate]:
    """Heading candidates of the body, outside the line ranges book.yaml drops (a contents list)."""
    start, end = config.body.start, config.body.end
    dropped = {n for d in config.drop if d.lines and not d.rule for n in range(d.lines[0], d.lines[1] + 1)}
    return [c for c in find_candidates(source, start, end, rules) if c.line not in dropped]


def _work_chapters(merge: _Merge, work: Work, guesses: list[HeadingGuess]) -> Work:
    """A work's chapters: the rule's matches, and the chapters written by hand that stay."""
    chapters = [merge.node(g, Chapter) for g in guesses]
    hand = [c for c in work.chapters if not c.rule]
    chapters += [c for c in hand if merge.kept(c, "a chapter written without a rule")]
    return work.model_copy(update={"chapters": sorted(chapters, key=lambda c: c.line), "parts": []})


def _single_work(merge: _Merge, work: Work, candidates: list[Candidate]) -> Work:
    """One work: chapters from the best counting run, parts from the part rules (two or more)."""
    chapter_guesses = [heading_from(c, {}) for c in best_chapter_sequence(candidates)]
    part_cands = longest_sequence([c for c in candidates if c.kind == "part_word"])
    part_guesses = [heading_from(c, {}) for c in part_cands] if len(part_cands) >= 2 else []
    chapters = [merge.node(g, Chapter) for g in chapter_guesses]
    hand_chapters = [c for p in work.parts for c in p.chapters if not c.rule]
    hand_chapters += [c for c in work.chapters if not c.rule]
    chapters += [c for c in hand_chapters if merge.kept(c, "a chapter written without a rule")]
    chapters.sort(key=lambda c: c.line)
    parts = [p.model_copy(update={"chapters": []}) for p in work.parts if not p.rule]
    parts = [p for p in parts if merge.kept(p, "a part written without a rule")]
    new_parts = [merge.node(g, Part) for g in part_guesses]
    if new_parts and chapters and chapters[0].line < min(p.line for p in new_parts):
        merge.notes.append("the parts a rule found come after the first chapter, so they were left out")
        new_parts = []
    parts = sorted([*parts, *new_parts], key=lambda p: p.line)
    if not parts:
        return work.model_copy(update={"chapters": chapters, "parts": []})
    homeless = [c for c in chapters if c.line < parts[0].line]
    if homeless:
        lines = ", ".join(str(c.line) for c in homeless)
        merge.notes.append(f"chapters before the first part (lines {lines}) were left out of the parts")
    filled = []
    for i, part in enumerate(parts):
        end = parts[i + 1].line if i + 1 < len(parts) else None
        inside = [c for c in chapters if c.line > part.line and (end is None or c.line < end)]
        filled.append(part.model_copy(update={"chapters": inside}))
    return work.model_copy(update={"chapters": [], "parts": filled})


def _structure(merge: _Merge, source: Source) -> Structure:
    structure = merge.config.structure
    candidates = _candidates(merge.config, source, merge.rules)
    works = structure.works
    if len(works) == 1 and works[0].implicit:
        new_works = [_single_work(merge, works[0], candidates)]
    else:  # an anthology: chapter numbers restart in each work
        new_works = []
        for i, work in enumerate(works):
            first = (work.line or merge.config.body.start) + work.heading_lines
            end = works[i + 1].line if i + 1 < len(works) else None
            guesses = chapters_between(candidates, first, (end or merge.config.body.end + 1), {})
            new_works.append(_work_chapters(merge, work, guesses))
    front = [s for s in structure.front if merge.kept(s, "a front section")]
    back = [s for s in structure.back if merge.kept(s, "a back section")]
    return Structure(front=front, works=new_works, back=back)


def _drops(merge: _Merge, source: Source) -> list[Drop]:
    start, end = merge.config.body.start, merge.config.body.end
    kept = [d for d in merge.config.drop if not d.rule]
    found = [
        Drop(lines=(s.first, s.last), reason=s.rule.reason or s.rule.id, rule=s.rule.id)
        for s in rule_spans(merge.rules, source, start, end, "drop")
    ]
    return [*kept, *found]


def _blocks(merge: _Merge, source: Source) -> list[Block]:
    start, end = merge.config.body.start, merge.config.body.end
    found = [
        Block.model_validate({"lines": (s.first, s.last), "kind": s.rule.block, "rule": s.rule.id})
        for s in rule_spans(merge.rules, source, start, end, "block")
    ]
    kept = []
    for block in merge.config.blocks:
        if block.rule:
            continue
        if any(overlaps(block.lines, f.lines) for f in found):
            merge.notes.append(
                f"the block at lines {block.lines[0]}-{block.lines[1]} was replaced by a rule's block"
            )
            continue
        kept.append(block)
    return sorted([*kept, *found], key=lambda b: b.lines)


def rematerialise(config: BookConfig, source: Source) -> tuple[BookConfig, list[str]]:
    """book.yaml with every rule-made entry rewritten from the current rule set, and its rules
    recorded with their match counts. Raises ConfigError if the result is not valid."""
    rules = effective_rules(config.book_rules())
    merge = _Merge(config, rules)
    for ref in iter_nodes(config.structure):
        if isinstance(ref.node, Chapter | Part):
            merge.old[ref.line] = ref.node
    structure = _structure(merge, source)
    data = config.model_dump(mode="json", exclude_defaults=True)
    data["source"] = config.source.model_dump(mode="json")
    data["structure"] = structure.model_dump(mode="json", exclude_defaults=True)
    data["drop"] = [d.model_dump(mode="json", exclude_defaults=True) for d in _drops(merge, source)]
    data["blocks"] = [b.model_dump(mode="json", exclude_defaults=True) for b in _blocks(merge, source)]
    data["rules"] = {
        "version": config.rules.version if config.rules else RULES_VERSION,
        "items": recorded(rules, source, config.body.start, config.body.end),
    }
    return parse_config(data), merge.notes
