"""The `init` refinement loop (design D7): plan -> run -> gates -> review -> patch.

The LLM only ever changes book.yaml. Every proposal is parsed and validated against the
schema and the source; an invalid one becomes an issue for the next iteration while the
last valid book.yaml is kept. The loop stops when nothing is left to fix, when the same
issues come back twice in a row, or after `max_iterations`. Each iteration is saved under
books/<slug>/.init/iter-NN/.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from gutenpub.analyse import Analysis
from gutenpub.config import BookConfig, ConfigError, dump_config, parse_config_text, validate_against_source
from gutenpub.excerpts import patch_excerpts, plan_excerpts, review_excerpts
from gutenpub.gates import PIPELINE_CODES, GateIssue, GateReport, run_gates
from gutenpub.llm import CONFIG_ANSWER, REVIEW_ANSWER, AnthropicClient, Client, LLMError, Usage, render, system_prompt
from gutenpub.source import Source


@dataclass
class LoopOutcome:
    config: BookConfig
    gates: GateReport
    iterations: int
    stop_reason: str
    remaining: list[str]
    usage: Usage
    summary: list[str] = field(default_factory=list)
    dismissed: list[str] = field(default_factory=list)  # warnings Claude dismissed, with the reason
    notes: list[str] = field(default_factory=list)  # Claude's notes from the plan and patch steps
    answers: list[str] = field(default_factory=list)  # the last review's answer to each hint and question
    unanswered: list[str] = field(default_factory=list)  # hints of the final book the review left unanswered


def config_yaml(config: BookConfig) -> str:
    return dump_config(config)


def proposal(answer: dict, source: Source) -> tuple[BookConfig | None, list[GateIssue]]:
    """Parse and validate a book.yaml proposed by the LLM."""
    text = answer.get("book_yaml", "")
    try:
        config = parse_config_text(text)
        validate_against_source(config, source)
    except ConfigError as error:
        return None, [GateIssue("invalid_patch", f"the proposed book.yaml was rejected: {issue}", "error")
                      for issue in error.issues]
    return config, []


def review_issue(item: dict) -> GateIssue:
    line = int(item.get("line") or 0) or None
    message = str(item.get("problem", "")).strip()
    fix = str(item.get("fix", "")).strip()
    return GateIssue("review", f"{message} Fix: {fix}" if fix else message, "warning", line)


def issue_key(issue: GateIssue) -> tuple:
    if issue.code == "review":  # wording varies between calls; the line and gist do not
        return (issue.code, issue.line, issue.message.split(" Fix:")[0].strip().lower()[:80])
    return issue.key()


def issues_text(issues: list[GateIssue]) -> str:
    return "\n".join(f"- {issue}" for issue in issues) or "- none"


UNDISMISSIBLE = frozenset({"review", "invalid_patch", "llm_error", "epubcheck_unavailable"}) | PIPELINE_CODES
CITED = re.compile(r"\blines?\s+(\d+)(?:\s*(?:-|–|to|and)\s*(\d+))?", re.I)
MAX_NOTES = 30


def dismissible(issue: GateIssue) -> bool:
    """Only a deterministic warning can be dismissed: never an error or a finding of the review."""
    return issue.severity == "warning" and issue.code not in UNDISMISSIBLE


def dismissal_key(issue: GateIssue) -> tuple[str, int]:
    return (issue.code, issue.line or 0)


def accept_dismissals(answer: dict, actionable: list[GateIssue]) -> tuple[dict[tuple[str, int], str], list[str]]:
    """Dismissals that name a dismissible warning of this iteration; the others are refused in a note."""
    open_warnings = {dismissal_key(i): i for i in actionable if dismissible(i)}
    accepted, refused = {}, []
    for item in answer.get("dismissed") or []:
        key = (str(item.get("code", "")), int(item.get("line") or 0))
        reason = str(item.get("reason", "")).strip()
        if key in open_warnings and reason:
            accepted[key] = f"{open_warnings[key]} -- dismissed: {reason}"
        else:
            refused.append(f"dismissal of {key[0]} (line {key[1]}) refused: only a deterministic warning "
                           "of the current check, with a reason, can be dismissed")
    return accepted, refused


def cited_lines(texts: list[str], line_count: int) -> list[tuple[int, int]]:
    """Source line ranges mentioned in notes or hints ("line 324", "lines 318-335")."""
    spans = []
    for text in texts:
        for match in CITED.finditer(text):
            first = int(match.group(1))
            last = int(match.group(2) or first)
            if 1 <= first <= last <= line_count and last - first <= 40:
                spans.append((first, last))
    return spans


def answer_text(item: dict) -> str:
    return f"{str(item.get('about', '')).strip()}: {item.get('decision', '?')} ({str(item.get('reason', '')).strip()})"


def unanswered_hints(hints: list[str], answers: list[dict], line_count: int) -> list[str]:
    """Hints whose source lines no answer of the review mentions."""
    answered = cited_lines([str(a.get("about", "")) for a in answers], line_count)
    left = []
    for hint in hints:
        spans = cited_lines([hint.split(":")[0]], line_count)
        if spans and not any(a <= b2 and a2 <= b for a, b in spans for a2, b2 in answered):
            left.append(hint)
    return left


def notes_text(notes: list[str], dismissed: dict[tuple[str, int], str]) -> str:
    lines = [f"- {note}" for note in notes[-MAX_NOTES:]]
    lines += [f"- dismissed warning: {text}" for text in dismissed.values()]
    return "\n".join(lines) or "- none"


def audit_text(gates: GateReport) -> str:
    """The built book in numbers, and the audit's hints, for the reviewer."""
    lines = [f"- {key.replace('_', ' ')}: {value}" for key, value in gates.stats.items()]
    lines += [f"- hint: {hint}" for hint in gates.hints]
    return "\n".join(lines) or "- none"


def save_iteration(folder: Path, config: BookConfig, gates: GateReport, issues: list[GateIssue], usage: Usage,
                   notes: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "book.yaml").write_text(dump_config(config), encoding="utf-8")
    (folder / "gates.json").write_text(json.dumps(gates.to_data(), indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "issues.json").write_text(json.dumps([vars(i) for i in issues], indent=2, ensure_ascii=False),
                                        encoding="utf-8")
    (folder / "usage.json").write_text(json.dumps({**vars(usage), "notes": notes}, indent=2, ensure_ascii=False),
                                       encoding="utf-8")


def run_loop(
    book_dir: Path,
    source: Source,
    analysis: Analysis,
    draft: BookConfig,
    *,
    client: Client | None = None,
    epubcheck: bool = True,
    max_iterations: int = 5,
) -> LoopOutcome:
    client = client or AnthropicClient()
    system = system_prompt()
    history = book_dir / ".init"
    if history.exists():
        shutil.rmtree(history)
    total = Usage()
    pending: list[GateIssue] = []
    notes: list[str] = []
    all_notes: list[str] = []  # every step's notes, so an open question reaches the next review
    dismissed: dict[tuple[str, int], str] = {}
    answers: list[dict] = []  # of the last review
    reviewed = False
    # A round's usage.json counts the call that wrote its book.yaml (plan or patch) and its review.
    authoring = Usage()

    # Plan: the LLM drafts book.yaml from the facts, the heuristic draft and excerpts.
    current = draft
    try:
        answer = client.ask(
            "plan",
            system,
            render("plan", facts=json.dumps(analysis.facts(), ensure_ascii=False, indent=1),
                   draft=config_yaml(draft), excerpts=plan_excerpts(analysis)),
            CONFIG_ANSWER,
        )
        authoring = answer.usage
        planned, pending = proposal(answer.data, source)
        notes = [str(n) for n in answer.data.get("notes", [])]
        all_notes += [f"plan: {n}" for n in notes]
        if planned:
            current = planned
    except LLMError as error:
        pending = [GateIssue("llm_error", str(error), "warning")]
    failed = any(i.code == "llm_error" for i in pending)  # no LLM: keep the draft, stop after one gate run

    previous_keys: frozenset | None = None
    stop_reason = "max_iterations"
    gates = GateReport()
    issues: list[GateIssue] = []
    iteration = 0
    for iteration in range(1, max_iterations + 1):
        step_usage, authoring = authoring, Usage()
        gates = run_gates(current, source, analysis=analysis, epubcheck=epubcheck)
        # A warning Claude dismissed with a reason is not raised again; it stays listed in book.yaml.
        gate_issues = [i for i in gates.issues if not (dismissible(i) and dismissal_key(i) in dismissed)]
        issues = [*pending, *gate_issues]
        if not gates.book_errors and gates.content is not None and not failed:
            cited = cited_lines([*all_notes, *gates.hints], source.line_count)
            try:
                answer = client.ask(
                    "review",
                    system,
                    render("review", config=config_yaml(current), gates=issues_text(gate_issues),
                           audit=audit_text(gates), notes=notes_text(all_notes, dismissed),
                           excerpts=review_excerpts(current, gates.content, source, analysis, cited=cited)),
                    REVIEW_ANSWER,
                )
                step_usage.add(answer.usage)
                issues += [review_issue(item) for item in answer.data.get("issues", [])]
                answers = list(answer.data.get("answers") or [])
                reviewed = True
            except LLMError as error:
                issues.append(GateIssue("llm_error", str(error), "warning"))
                failed = True
        total.add(step_usage)
        save_iteration(history / f"iter-{iteration:02d}", current, gates, issues, step_usage,
                       [*notes, *(f"review answer: {answer_text(a)}" for a in answers)])

        # gutenpub's own faults cannot be fixed in book.yaml: they are reported, not patched.
        actionable = [i for i in issues
                      if i.code not in ("llm_error", "epubcheck_unavailable") and i.code not in PIPELINE_CODES]
        keys = frozenset(issue_key(i) for i in actionable)
        if failed:  # never report convergence for a review that did not happen
            stop_reason = "llm_error"
            break
        if not actionable:
            stop_reason = "converged"
            break
        if keys == previous_keys:
            stop_reason = "no_progress"
            break
        if iteration == max_iterations:
            break
        previous_keys = keys

        # Patch: the LLM fixes the issues in book.yaml; an invalid answer becomes an issue.
        lines = [i.line for i in actionable if i.line]
        try:
            answer = client.ask(
                "patch",
                system,
                render("patch", issues=issues_text(actionable), config=config_yaml(current),
                       excerpts=patch_excerpts(source, lines)),
                CONFIG_ANSWER,
            )
            authoring = answer.usage
            patched, pending = proposal(answer.data, source)
            notes = [str(n) for n in answer.data.get("notes", [])]
            accepted, refused = accept_dismissals(answer.data, actionable)
            dismissed.update(accepted)
            notes += refused
            all_notes += [f"patch {iteration}: {n}" for n in notes]
            if patched:
                current = patched
        except LLMError as error:
            pending = [GateIssue("llm_error", str(error), "warning")]
            stop_reason = "llm_error"
            break

    remaining = [str(i) for i in issues if stop_reason != "converged" and i.code not in PIPELINE_CODES]
    summary = [
        f"LLM loop ({client.model}): {iteration} iteration(s), stopped: {stop_reason.replace('_', ' ')}",
        f"tokens: {total.describe()}",
        f"history: {history.relative_to(book_dir.parent.parent) if book_dir.parent.parent in history.parents else history}",
    ]
    (history / "summary.yaml").write_text(
        yaml.safe_dump({"iterations": iteration, "stop_reason": stop_reason, "model": client.model,
                        "usage": vars(total), "remaining": remaining,
                        "dismissed": list(dismissed.values())}, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    unanswered = unanswered_hints(gates.hints, answers, source.line_count) if reviewed else []
    return LoopOutcome(current, gates, iteration, stop_reason, remaining, total, summary,
                       dismissed=list(dismissed.values()), notes=all_notes,
                       answers=[answer_text(a) for a in answers], unanswered=unanswered)
