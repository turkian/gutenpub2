"""The finding every check reports: gates, the best-practices audit, the LLM review."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Severity = Literal["error", "warning"]

# gutenpub's own faults (a malformed EPUB): reported to the user, never sent to the LLM,
# because no change to book.yaml can fix them.
PIPELINE_CODES = frozenset({"package"})


@dataclass(frozen=True)
class GateIssue:
    code: str
    message: str
    severity: Severity = "warning"
    line: int | None = None

    def __str__(self) -> str:
        where = f" (line {self.line})" if self.line else ""
        return f"[{self.severity}] {self.code}{where}: {self.message}"

    def key(self) -> tuple[str, int | None, str]:
        return (self.code, self.line, self.message)
