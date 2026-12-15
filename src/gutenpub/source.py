"""Reading the source text and the "line space" every other module refers to.

The source file is never written. It is normalised in memory (UTF-8 BOM removed,
CRLF/CR converted to LF) and split into lines numbered from 1. Every line number in
book.yaml refers to this normalised form.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

BOM = "﻿"


def normalise_text(raw: str) -> str:
    """Remove a leading BOM and convert CRLF and CR line endings to LF."""
    if raw.startswith(BOM):
        raw = raw[1:]
    return raw.replace("\r\n", "\n").replace("\r", "\n")


@dataclass(frozen=True)
class Source:
    """A normalised source text, addressed by 1-based line numbers."""

    text: str
    lines: tuple[str, ...]

    @classmethod
    def from_text(cls, raw: str) -> Source:
        text = normalise_text(raw)
        body = text[:-1] if text.endswith("\n") else text
        return cls(text=text, lines=tuple(body.split("\n")))

    @classmethod
    def read(cls, path: Path) -> Source:
        return cls.from_text(path.read_bytes().decode("utf-8"))

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def sha256(self) -> str:
        """Hash of the normalised text, stored in book.yaml to bind it to the source."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def line(self, number: int) -> str:
        """Return line `number` (1-based)."""
        if not 1 <= number <= self.line_count:
            raise IndexError(f"line {number} outside 1..{self.line_count}")
        return self.lines[number - 1]

    def span(self, first: int, last: int) -> list[str]:
        """Return lines first..last inclusive (1-based)."""
        return list(self.lines[first - 1 : last])
