"""EPUBCheck runner: finding the command and surviving a checker that misbehaves."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from gutenpub import epubcheck


@pytest.fixture
def no_jar(monkeypatch, tmp_path):
    """No $EPUBCHECK_JAR and an empty home: only a launcher on PATH can be found."""
    monkeypatch.delenv("EPUBCHECK_JAR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)


def fake_which(found: dict[str, str]):
    return found.get


def test_launcher_on_path_is_used_without_a_jar(no_jar, monkeypatch):
    monkeypatch.setattr(epubcheck.shutil, "which", fake_which({"java": "/bin/java", "epubcheck": "/bin/ec"}))
    assert epubcheck.find_command() == ["/bin/ec"]


def test_jar_wins_over_launcher(monkeypatch):
    monkeypatch.setenv("EPUBCHECK_JAR", "/opt/epubcheck.jar")
    monkeypatch.setattr(epubcheck.shutil, "which", fake_which({"java": "/bin/java", "epubcheck": "/bin/ec"}))
    assert epubcheck.find_command() == ["/bin/java", "-jar", "/opt/epubcheck.jar"]


def test_nothing_found_is_reported_unavailable(no_jar, monkeypatch, tmp_path):
    monkeypatch.setattr(epubcheck.shutil, "which", fake_which({}))
    result = epubcheck.run_epubcheck(tmp_path / "book.epub")
    assert not result.available and not result.ok


@pytest.fixture
def launcher(no_jar, monkeypatch):
    monkeypatch.setattr(epubcheck.shutil, "which", fake_which({"epubcheck": "/bin/ec"}))


def test_hung_checker_times_out(launcher, monkeypatch, tmp_path):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="epubcheck", timeout=kwargs["timeout"])

    monkeypatch.setattr(epubcheck.subprocess, "run", hang)
    result = epubcheck.run_epubcheck(tmp_path / "book.epub")
    assert result.available and not result.ok
    assert result.messages == [f"EPUBCheck did not finish within {epubcheck.TIMEOUT_S} s"]


def test_checker_that_cannot_start_is_unavailable(launcher, monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise PermissionError("permission denied")

    monkeypatch.setattr(epubcheck.subprocess, "run", refuse)
    result = epubcheck.run_epubcheck(tmp_path / "book.epub")
    assert not result.available
    assert "could not be started: permission denied" in result.messages[0]


def test_missing_report_quotes_the_last_error_line(launcher, monkeypatch, tmp_path):
    def crash(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="starting\nOutOfMemoryError\n")

    monkeypatch.setattr(epubcheck.subprocess, "run", crash)
    result = epubcheck.run_epubcheck(tmp_path / "book.epub")
    assert result.messages == ["EPUBCheck did not produce a report: OutOfMemoryError"]


def test_report_is_read(launcher, monkeypatch, tmp_path):
    report = {
        "checker": {"nError": 1, "nFatal": 0, "nWarning": 2},
        "messages": [
            {"severity": "ERROR", "ID": "RSC-005", "message": "bad", "locations": [{"path": "a", "line": 3}]}
        ],
    }

    def write_report(command, **kwargs):
        Path(command[command.index("--json") + 1]).write_text(json.dumps(report))
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="")

    monkeypatch.setattr(epubcheck.subprocess, "run", write_report)
    result = epubcheck.run_epubcheck(tmp_path / "book.epub")
    assert (result.errors, result.fatals, result.warnings) == (1, 0, 2)
    assert result.messages == ["ERROR RSC-005: bad (a:3)"]
