"""Lookups the LLM asks for when the excerpts do not show what it needs (change add-book-rules, R5).

- A **probe** is a pattern run against the whole body: the answer gives its match count and the
  first matches with their line numbers and a little context. The LLM finds the line of a
  heading it knows the text of, or tries a rule before it writes it into book.yaml.
- A **span** is a range of source lines, shown as they are.

Both stay within fixed budgets, so the LLM sees what its question matches, never the whole book.
A probe is checked like a book.yaml pattern (length, compilation, a per-line timeout) and also
has a time budget for the whole body.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import regex

from gutenpub.excerpts import numbered
from gutenpub.source import Source
from gutenpub.validation import MAX_PATTERN_LENGTH, PATTERN_TIMEOUT_S

MAX_ROUNDS = 2  # lookup rounds in one step; they do not count as loop iterations
PROBE_MATCHES = 40  # matches shown per probe
PROBE_CONTEXT = 2  # lines shown above and below each match
PROBE_BUDGET_S = 2.0  # time for one probe over the whole body
MAX_PROBES = 5  # probes per round
SPAN_LINES = 400  # lines of spans per round


@dataclass(frozen=True)
class Lookups:
    probes: list[str]
    spans: list[tuple[int, int]]

    @property
    def empty(self) -> bool:
        return not self.probes and not self.spans


def requested(data: dict[str, Any]) -> Lookups:
    """The lookups an answer asks for (none when it carries none, or only malformed ones)."""
    probes = [str(p) for p in data.get("probes") or [] if str(p).strip()]
    spans = []
    for item in data.get("show") or []:
        try:
            first, last = int(item["first"]), int(item["last"])
        except (KeyError, TypeError, ValueError):
            continue
        spans.append((min(first, last), max(first, last)))
    return Lookups(probes, spans)


def _windows(lines: list[int], radius: int) -> list[tuple[int, int]]:
    windows: list[tuple[int, int]] = []
    for n in lines:
        a, b = n - radius, n + radius
        if windows and a <= windows[-1][1] + 1:
            windows[-1] = (windows[-1][0], b)
        else:
            windows.append((a, b))
    return windows


def probe(pattern: str, source: Source, start: int, end: int) -> str:
    """One probe's answer: its match count and first matches, or why it could not run."""
    head = f"### probe {pattern!r}"
    if len(pattern) > MAX_PATTERN_LENGTH:
        return f"{head}: not run, longer than {MAX_PATTERN_LENGTH} characters\n"
    try:
        compiled = regex.compile(pattern)
    except regex.error as error:
        return f"{head}: not run, it does not compile: {error}\n"
    matches: list[int] = []
    started = time.monotonic()
    for n in range(start, end + 1):
        if time.monotonic() - started > PROBE_BUDGET_S:
            return f"{head}: stopped at line {n}, over {PROBE_BUDGET_S}s for the body; narrow the pattern\n"
        try:
            if compiled.search(source.line(n), timeout=PATTERN_TIMEOUT_S):
                matches.append(n)
        except TimeoutError:
            return f"{head}: stopped, too slow (over {PATTERN_TIMEOUT_S}s) on line {n}; narrow the pattern\n"
    if not matches:
        return f"{head}: no line of the body (lines {start}-{end}) matches\n"
    shown = matches[:PROBE_MATCHES]
    lines = [f"{head}: {len(matches)} matching line(s): {', '.join(map(str, shown))}"]
    if len(matches) > len(shown):
        lines[0] += f" … (first {len(shown)} shown)"
    for a, b in _windows(shown, PROBE_CONTEXT):
        lines += [*numbered(source, max(a, start), min(b, end)), ""]
    return "\n".join(lines) + "\n"


def show(spans: list[tuple[int, int]], source: Source) -> str:
    """The requested line spans, up to SPAN_LINES lines in all; a cut span is said to be cut."""
    left = SPAN_LINES
    parts = []
    for asked_first, asked_last in spans:
        first, last = max(1, asked_first), min(source.line_count, asked_last)
        if first > last:
            parts.append(f"### lines {first}-{last}: outside book.txt (1-{source.line_count})\n")
            continue
        if left <= 0:
            parts.append(
                f"### lines {first}-{last}: not shown, the budget of {SPAN_LINES} lines is used up\n"
            )
            continue
        cut = min(last, first + left - 1)
        note = f" (cut short at line {cut}: the budget is {SPAN_LINES} lines a round)" if cut < last else ""
        parts.append(f"### lines {first}-{cut}{note}\n" + "\n".join(numbered(source, first, cut)) + "\n")
        left -= cut - first + 1
    return "\n".join(parts)


def resolve(lookups: Lookups, source: Source, start: int, end: int) -> str:
    """The answers to one round of lookups, as excerpt text."""
    parts = [probe(p, source, start, end) for p in lookups.probes[:MAX_PROBES]]
    if len(lookups.probes) > MAX_PROBES:
        parts.append(f"(only the first {MAX_PROBES} probes were run)\n")
    if lookups.spans:
        parts.append(show(lookups.spans, source))
    return "\n".join(parts)


def follow_up(results: str, rounds_left: int) -> str:
    """The text added to the prompt for the next call of the same step."""
    if rounds_left > 0:
        last = f"You may look up again ({rounds_left} round(s) left), or answer now."
    else:
        last = "No lookups are left: answer now, with `probes` and `show` empty."
    return (
        "\n\n## Results of your lookups (line numbers on the left)\n\n"
        f"{results}\n"
        "Use these line numbers as if the excerpts had shown them. Answer the request above in full. "
        f"{last}\n"
    )
