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
from typing import Any

import yaml

from gutenpub.analyse import Analysis
from gutenpub.blocks import BookContent
from gutenpub.config import BookConfig, dump_config
from gutenpub.excerpts import patch_excerpts, plan_excerpts, review_excerpts
from gutenpub.gates import GateReport, run_gates
from gutenpub.issues import PIPELINE_CODES, GateIssue
from gutenpub.llm import (
    CONFIG_ANSWER,
    REVIEW_ANSWER,
    Answer,
    AnthropicClient,
    Client,
    LLMError,
    Usage,
    render,
    system_prompt,
)
from gutenpub.lookups import MAX_ROUNDS, follow_up, requested, resolve
from gutenpub.proposal import proposal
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


def review_issue(item: dict[str, Any]) -> GateIssue:
    line = int(item.get("line") or 0) or None
    message = str(item.get("problem", "")).strip()
    fix = str(item.get("fix", "")).strip()
    return GateIssue("review", f"{message} Fix: {fix}" if fix else message, "warning", line)


def issue_key(issue: GateIssue) -> tuple[str, int | None, str]:
    if issue.code == "review":  # wording varies between calls; the line and gist do not
        return (issue.code, issue.line, issue.message.split(" Fix:")[0].strip().lower()[:80])
    return issue.key()


def issues_text(issues: list[GateIssue]) -> str:
    return "\n".join(f"- {issue}" for issue in issues) or "- none"


UNDISMISSIBLE = frozenset({"review", "invalid_patch", "llm_error", "epubcheck_unavailable"}) | PIPELINE_CODES
# Issues no book.yaml patch can fix: an unreachable LLM, a missing EPUBCheck, gutenpub's own faults.
NOT_ACTIONABLE = frozenset({"llm_error", "epubcheck_unavailable"}) | PIPELINE_CODES
CITED = re.compile(r"\blines?\s+(\d+)(?:\s*(?:-|–|to|and)\s*(\d+))?", re.IGNORECASE)
MAX_NOTES = 30
MAX_CITED_SPAN = 40  # a wider "lines a-b" mention is a range of chapters, not a passage to show


def dismissible(issue: GateIssue) -> bool:
    """Only a deterministic warning can be dismissed: never an error or a finding of the review."""
    return issue.severity == "warning" and issue.code not in UNDISMISSIBLE


def dismissal_key(issue: GateIssue) -> tuple[str, int]:
    return (issue.code, issue.line or 0)


def accept_dismissals(
    answer: dict[str, Any], actionable: list[GateIssue]
) -> tuple[dict[tuple[str, int], str], list[str]]:
    """Dismissals that name a dismissible warning of this iteration; the others are refused in a note."""
    open_warnings = {dismissal_key(i): i for i in actionable if dismissible(i)}
    accepted: dict[tuple[str, int], str] = {}
    refused: list[str] = []
    for item in answer.get("dismissed") or []:
        key = (str(item.get("code", "")), int(item.get("line") or 0))
        reason = str(item.get("reason", "")).strip()
        if key in open_warnings and reason:
            accepted[key] = f"{open_warnings[key]} -- dismissed: {reason}"
        else:
            refused.append(
                f"dismissal of {key[0]} (line {key[1]}) refused: only a deterministic warning "
                "of the current check, with a reason, can be dismissed"
            )
    return accepted, refused


def cited_lines(texts: list[str], line_count: int) -> list[tuple[int, int]]:
    """Source line ranges mentioned in notes or hints ("line 324", "lines 318-335")."""
    spans: list[tuple[int, int]] = []
    for text in texts:
        for match in CITED.finditer(text):
            first = int(match.group(1))
            last = int(match.group(2) or first)
            if 1 <= first <= last <= line_count and last - first <= MAX_CITED_SPAN:
                spans.append((first, last))
    return spans


def answer_text(item: dict[str, Any]) -> str:
    about = str(item.get("about", "")).strip()
    reason = str(item.get("reason", "")).strip()
    return f"{about}: {item.get('decision', '?')} ({reason})"


def unanswered_hints(hints: list[str], answers: list[dict[str, Any]], line_count: int) -> list[str]:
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


def save_iteration(
    folder: Path,
    config: BookConfig,
    gates: GateReport,
    issues: list[GateIssue],
    usage: Usage,
    notes: list[str],
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "book.yaml").write_text(dump_config(config), encoding="utf-8")
    (folder / "gates.json").write_text(
        json.dumps(gates.to_data(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (folder / "issues.json").write_text(
        json.dumps([vars(i) for i in issues], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (folder / "usage.json").write_text(
        json.dumps({**vars(usage), "notes": notes}, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _stop_reason(
    failed: bool, actionable: list[GateIssue], keys: frozenset[object], previous: frozenset[object] | None
) -> str | None:
    if failed:  # never report convergence for a review that did not happen
        return "llm_error"
    if not actionable:
        return "converged"
    if keys == previous:
        return "no_progress"
    return None


class _Loop:
    """The loop's state between steps: the current book.yaml, notes, dismissals and token usage."""

    def __init__(
        self,
        book_dir: Path,
        source: Source,
        analysis: Analysis,
        draft: BookConfig,
        client: Client,
        *,
        epubcheck: bool,
    ) -> None:
        self.book_dir = book_dir
        self.source = source
        self.analysis = analysis
        self.client = client
        self.epubcheck = epubcheck
        self.system = system_prompt()
        self.history = book_dir / ".init"
        self.current = draft
        self.total = Usage()
        self.pending: list[GateIssue] = []  # issues from the last proposal, for the next round
        self.notes: list[str] = []  # the last plan or patch step's notes
        self.all_notes: list[str] = []  # every step's notes, so an open question reaches the next review
        self.dismissed: dict[tuple[str, int], str] = {}
        self.answers: list[dict[str, Any]] = []  # of the last review
        self.reviewed = False
        self.failed = False  # no LLM: keep the draft, stop after one gate run
        # A round's usage.json counts the call that wrote its book.yaml (plan or patch) and its review.
        self.authoring = Usage()

    def ask(self, step: str, prompt: str, schema: dict[str, Any]) -> Answer:
        """One step's answer. While it asks for lookups (probes, line spans) and rounds are left,
        the results are added to the prompt and the step is asked again; the usage adds up."""
        answer = self.client.ask(step, self.system, prompt, schema)
        usage = Usage()
        usage.add(answer.usage)
        start, end = self.current.body.start, self.current.body.end
        for round_ in range(1, MAX_ROUNDS + 1):
            lookups = requested(answer.data)
            if lookups.empty:
                break
            prompt += follow_up(resolve(lookups, self.source, start, end), MAX_ROUNDS - round_)
            answer = self.client.ask(step, self.system, prompt, schema)
            usage.add(answer.usage)
        return Answer(answer.data, usage)

    def plan(self, draft: BookConfig) -> None:
        """The LLM drafts book.yaml from the facts, the heuristic draft and excerpts."""
        try:
            answer = self.ask(
                "plan",
                render(
                    "plan",
                    facts=json.dumps(self.analysis.facts(), ensure_ascii=False, indent=1),
                    draft=dump_config(draft),
                    excerpts=plan_excerpts(self.analysis),
                ),
                CONFIG_ANSWER,
            )
        except LLMError as error:
            self.pending = [GateIssue("llm_error", str(error), "warning")]
            self.failed = True
            return
        self.authoring = answer.usage
        planned, self.pending, rule_notes = proposal(answer.data, self.source, draft)
        self.notes = [str(n) for n in answer.data.get("notes", [])] + rule_notes
        self.all_notes += [f"plan: {n}" for n in self.notes]
        if planned:
            self.current = planned

    def check(self, iteration: int) -> tuple[GateReport, list[GateIssue]]:
        """Run the gates and, when the book builds, the review; save the round."""
        step_usage, self.authoring = self.authoring, Usage()
        gates = run_gates(self.current, self.source, analysis=self.analysis, epubcheck=self.epubcheck)
        # A warning Claude dismissed with a reason is not raised again; it stays listed in book.yaml.
        gate_issues = [i for i in gates.issues if not (dismissible(i) and dismissal_key(i) in self.dismissed)]
        issues = [*self.pending, *gate_issues]
        if not gates.book_errors and gates.content is not None and not self.failed:
            issues += self.review(gates, gates.content, gate_issues, step_usage)
        self.total.add(step_usage)
        save_iteration(
            self.history / f"iter-{iteration:02d}",
            self.current,
            gates,
            issues,
            step_usage,
            [*self.notes, *(f"review answer: {answer_text(a)}" for a in self.answers)],
        )
        return gates, issues

    def review(
        self, gates: GateReport, content: BookContent, gate_issues: list[GateIssue], usage: Usage
    ) -> list[GateIssue]:
        cited = cited_lines([*self.all_notes, *gates.hints], self.source.line_count)
        try:
            answer = self.ask(
                "review",
                render(
                    "review",
                    config=dump_config(self.current),
                    gates=issues_text(gate_issues),
                    audit=audit_text(gates),
                    notes=notes_text(self.all_notes, self.dismissed),
                    excerpts=review_excerpts(self.current, content, self.source, self.analysis, cited=cited),
                ),
                REVIEW_ANSWER,
            )
        except LLMError as error:
            self.failed = True
            return [GateIssue("llm_error", str(error), "warning")]
        usage.add(answer.usage)
        self.answers = list(answer.data.get("answers") or [])
        self.reviewed = True
        return [review_issue(item) for item in answer.data.get("issues", [])]

    def patch(self, actionable: list[GateIssue], iteration: int) -> bool:
        """The LLM fixes the issues in book.yaml; an invalid answer becomes an issue.

        Returns False when the LLM could not be asked."""
        lines = [i.line for i in actionable if i.line]
        try:
            answer = self.ask(
                "patch",
                render(
                    "patch",
                    issues=issues_text(actionable),
                    config=dump_config(self.current),
                    excerpts=patch_excerpts(self.source, lines),
                ),
                CONFIG_ANSWER,
            )
        except LLMError as error:
            self.pending = [GateIssue("llm_error", str(error), "warning")]
            return False
        self.authoring = answer.usage
        patched, self.pending, rule_notes = proposal(answer.data, self.source, self.current)
        self.notes = [str(n) for n in answer.data.get("notes", [])] + rule_notes
        accepted, refused = accept_dismissals(answer.data, actionable)
        self.dismissed.update(accepted)
        self.notes += refused
        self.all_notes += [f"patch {iteration}: {n}" for n in self.notes]
        if patched:
            self.current = patched
        return True

    def finish(
        self, iterations: int, stop_reason: str, gates: GateReport, issues: list[GateIssue]
    ) -> LoopOutcome:
        """Write summary.yaml and gather the outcome."""
        remaining = [str(i) for i in issues if stop_reason != "converged" and i.code not in PIPELINE_CODES]
        books_root = self.book_dir.parent.parent
        history = self.history.relative_to(books_root) if books_root in self.history.parents else self.history
        summary = [
            (
                f"LLM loop ({self.client.model}): {iterations} iteration(s), "
                f"stopped: {stop_reason.replace('_', ' ')}"
            ),
            f"tokens: {self.total.describe()}",
            f"history: {history}",
        ]
        self.history.mkdir(parents=True, exist_ok=True)
        (self.history / "summary.yaml").write_text(
            yaml.safe_dump(
                {
                    "iterations": iterations,
                    "stop_reason": stop_reason,
                    "model": self.client.model,
                    "usage": vars(self.total),
                    "remaining": remaining,
                    "dismissed": list(self.dismissed.values()),
                },
                sort_keys=False,
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        unanswered = (
            unanswered_hints(gates.hints, self.answers, self.source.line_count) if self.reviewed else []
        )
        return LoopOutcome(
            config=self.current,
            gates=gates,
            iterations=iterations,
            stop_reason=stop_reason,
            remaining=remaining,
            usage=self.total,
            summary=summary,
            dismissed=list(self.dismissed.values()),
            notes=self.all_notes,
            answers=[answer_text(a) for a in self.answers],
            unanswered=unanswered,
        )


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
    """Plan, then gates -> review -> patch until nothing is left to fix, no progress, or max_iterations."""
    loop = _Loop(book_dir, source, analysis, draft, client or AnthropicClient(), epubcheck=epubcheck)
    if loop.history.exists():
        shutil.rmtree(loop.history)
    loop.plan(draft)
    previous_keys: frozenset[object] | None = None
    stop_reason = None
    gates = GateReport()
    issues: list[GateIssue] = []
    iteration = 0
    for iteration in range(1, max_iterations + 1):
        gates, issues = loop.check(iteration)
        # gutenpub's own faults cannot be fixed in book.yaml: they are reported, not patched.
        actionable = [i for i in issues if i.code not in NOT_ACTIONABLE]
        keys: frozenset[object] = frozenset(issue_key(i) for i in actionable)
        stop_reason = _stop_reason(loop.failed, actionable, keys, previous_keys)
        if stop_reason or iteration == max_iterations:
            break
        previous_keys = keys
        if not loop.patch(actionable, iteration):
            stop_reason = "llm_error"
            break
    return loop.finish(iteration, stop_reason or "max_iterations", gates, issues)
