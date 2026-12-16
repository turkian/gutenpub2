"""Run EPUBCheck on a built EPUB and read its JSON report."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

TIMEOUT_S = 300  # a large illustrated book takes well under a minute; a hung JVM must not block init
# Where `pip install --user epubcheck` puts the jar, for any Python version.
USER_JAR_GLOB = ".local/lib/python3*/site-packages/epubcheck/epubcheck.jar"


@dataclass
class CheckResult:
    errors: int
    fatals: int
    warnings: int
    messages: list[str] = field(default_factory=list)
    available: bool = True

    @property
    def ok(self) -> bool:
        return self.available and self.errors == 0 and self.fatals == 0


def find_command() -> list[str] | None:
    """The EPUBCheck command: $EPUBCHECK_JAR, the jar of the `epubcheck` Python package,
    or an `epubcheck` launcher on PATH (Homebrew, Debian and pip all install one)."""
    jar = os.environ.get("EPUBCHECK_JAR")
    if not jar:
        candidates = sorted(Path.home().glob(USER_JAR_GLOB))
        jar = str(candidates[-1]) if candidates else None
    java = shutil.which("java")
    if jar and java:
        return [java, "-jar", jar]
    launcher = shutil.which("epubcheck")
    return [launcher] if launcher else None


def _message(message: dict[str, object]) -> str:
    where = ""
    locations = message.get("locations")
    if isinstance(locations, list) and locations and isinstance(locations[0], dict):
        loc = locations[0]
        where = f" ({loc.get('path')}:{loc.get('line')})"
    return f"{message.get('severity')} {message.get('ID')}: {message.get('message')}{where}"


def run_epubcheck(path: Path) -> CheckResult:
    """EPUBCheck's verdict on `path`; `available` is False when EPUBCheck cannot be run at all."""
    command = find_command()
    if command is None:
        return CheckResult(
            0, 0, 0, ["EPUBCheck not found: set EPUBCHECK_JAR to epubcheck.jar"], available=False
        )
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        try:
            # The command comes from the environment or a fixed lookup, never from book.yaml.
            completed = subprocess.run(  # noqa: S603
                [*command, str(path), "--json", str(report), "-q"],
                capture_output=True,
                text=True,
                check=False,
                timeout=TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return CheckResult(0, 1, 0, [f"EPUBCheck did not finish within {TIMEOUT_S} s"])
        except OSError as error:
            return CheckResult(0, 0, 0, [f"EPUBCheck could not be started: {error}"], available=False)
        if not report.exists():
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            reason = f": {detail[-1]}" if detail else ""
            return CheckResult(0, 1, 0, [f"EPUBCheck did not produce a report{reason}"])
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            return CheckResult(0, 1, 0, [f"EPUBCheck wrote an unreadable report: {error}"])
    checker = data.get("checker", {})
    return CheckResult(
        errors=checker.get("nError", 0),
        fatals=checker.get("nFatal", 0),
        warnings=checker.get("nWarning", 0),
        messages=[_message(m) for m in data.get("messages", []) if isinstance(m, dict)],
    )
