"""Run EPUBCheck on a built EPUB and read its JSON report."""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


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
    """EPUBCheck command: $EPUBCHECK_JAR, a jar installed by the `epubcheck` Python package, or `epubcheck`."""
    jar = os.environ.get("EPUBCHECK_JAR")
    if not jar:
        candidates = sorted(glob.glob(os.path.expanduser("~/.local/lib/python3*/site-packages/epubcheck/epubcheck.jar")))
        jar = candidates[-1] if candidates else None
    if jar and shutil.which("java"):
        return ["java", "-jar", jar]
    return None


def run_epubcheck(path: Path) -> CheckResult:
    command = find_command()
    if command is None:
        return CheckResult(0, 0, 0, ["EPUBCheck not found: set EPUBCHECK_JAR to epubcheck.jar"], available=False)
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        subprocess.run([*command, str(path), "--json", str(report), "-q"], capture_output=True, text=True, check=False)
        if not report.exists():
            return CheckResult(0, 1, 0, ["EPUBCheck did not produce a report"])
        data = json.loads(report.read_text(encoding="utf-8"))
    checker = data.get("checker", {})
    messages = []
    for message in data.get("messages", []):
        where = ""
        if message.get("locations"):
            loc = message["locations"][0]
            where = f" ({loc.get('path')}:{loc.get('line')})"
        messages.append(f"{message.get('severity')} {message.get('ID')}: {message.get('message')}{where}")
    return CheckResult(
        errors=checker.get("nError", 0),
        fatals=checker.get("nFatal", 0),
        warnings=checker.get("nWarning", 0),
        messages=messages,
    )
