"""LLM access for `init`: a small client interface, the Anthropic implementation, and prompts.

Prompts are versioned files in gutenpub/prompts/. The system prompt (rules + the book.yaml
JSON Schema) never changes within a run, so it is cached and shared by plan, review and
patch calls. Answers use structured output (JSON); a book.yaml travels as a YAML string
inside it and is validated by the caller against the full schema.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from importlib import resources
from typing import TYPE_CHECKING, Any, Literal, Protocol, get_args

from gutenpub.config import json_schema

if TYPE_CHECKING:
    from anthropic.types.beta import BetaContentBlockParam, BetaMessageParam, BetaOutputConfigParam

Effort = Literal["low", "medium", "high", "xhigh", "max"]

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT: Effort = "high"
MAX_TOKENS = 64_000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Lookups (see lookups.py): an answer that asks for any is answered with their results and asked again.
LOOKUPS = {
    "probes": {
        "type": "array",
        "description": "Patterns to run on the whole body; their matching lines come back. Empty if none.",
        "items": {"type": "string"},
    },
    "show": {
        "type": "array",
        "description": "Source line spans to see. Empty if none.",
        "items": {
            "type": "object",
            "properties": {"first": {"type": "integer"}, "last": {"type": "integer"}},
            "required": ["first", "last"],
            "additionalProperties": False,
        },
    },
}
CONFIG_ANSWER = {
    "type": "object",
    "properties": {
        "book_yaml": {"type": "string", "description": "The complete book.yaml."},
        "notes": {"type": "array", "items": {"type": "string"}},
        "dismissed": {
            "type": "array",
            "description": "Deterministic warnings that are wrong for this book, left unfixed on purpose.",
            "items": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "line": {"type": "integer", "description": "The warning's line, 0 if none."},
                    "reason": {"type": "string"},
                },
                "required": ["code", "line", "reason"],
                "additionalProperties": False,
            },
        },
        **LOOKUPS,
    },
    "required": ["book_yaml", "notes", "dismissed", "probes", "show"],
    "additionalProperties": False,
}
REVIEW_ANSWER = {
    "type": "object",
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "line": {"type": "integer", "description": "Source line, 0 if none."},
                    "problem": {"type": "string"},
                    "fix": {"type": "string"},
                },
                "required": ["line", "problem", "fix"],
                "additionalProperties": False,
            },
        },
        "answers": {
            "type": "array",
            "description": "One answer per hint and per open question in the notes.",
            "items": {
                "type": "object",
                "properties": {
                    "about": {
                        "type": "string",
                        "description": "The hint or question, starting with its source lines.",
                    },
                    "decision": {"type": "string", "enum": ["accepted", "issue"]},
                    "reason": {"type": "string"},
                },
                "required": ["about", "decision", "reason"],
                "additionalProperties": False,
            },
        },
        **LOOKUPS,
    },
    "required": ["issues", "answers", "probes", "show"],
    "additionalProperties": False,
}


class LLMError(Exception):
    """The LLM could not give a usable answer; the loop reports it and keeps the last valid book.yaml."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: Usage) -> None:
        for name in vars(self):
            setattr(self, name, getattr(self, name) + getattr(other, name))

    def describe(self) -> str:
        return (
            f"{self.calls} call(s), {self.input_tokens} input + {self.cache_read_tokens} cached + "
            f"{self.cache_write_tokens} cache-write tokens, {self.output_tokens} output tokens"
        )


@dataclass
class Answer:
    data: dict[str, Any]
    usage: Usage = field(default_factory=Usage)


class Client(Protocol):
    model: str

    def ask(
        self,
        step: str,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        images: list[bytes] | None = None,
    ) -> Answer: ...


def prompt_text(name: str) -> str:
    """A prompt file of gutenpub/prompts/."""
    return resources.files("gutenpub.prompts").joinpath(f"{name}.md").read_text(encoding="utf-8")


def render(name: str, **values: str) -> str:
    """A prompt with its `{{name}}` placeholders filled in."""
    text = prompt_text(name)
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def system_prompt() -> str:
    """The rules and the book.yaml JSON Schema: the same for every call of a run, so it is cached."""
    return prompt_text("system") + json.dumps(json_schema(), ensure_ascii=False, separators=(",", ":"))


def _effort(value: str) -> Effort | None:
    return next((effort for effort in get_args(Effort) if effort == value), None)


def _content(prompt: str, images: list[bytes] | None) -> str | list[BetaContentBlockParam]:
    """The user turn: the prompt alone, or the images first and then the question about them."""
    if not images:
        return prompt
    blocks: list[BetaContentBlockParam] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(image).decode("ascii"),
            },
        }
        for image in images
    ]
    blocks.append({"type": "text", "text": prompt})
    return blocks


class AnthropicClient:
    """Claude through the official SDK. Credentials come from the environment
    (ANTHROPIC_API_KEY, or an `ant auth login` profile)."""

    def __init__(self, model: str | None = None, effort: str | None = None) -> None:
        import anthropic  # noqa: PLC0415 -- the SDK loads only when Claude is actually used

        self.model = model or os.environ.get("GUTENPUB_MODEL") or DEFAULT_MODEL
        self.effort = effort or os.environ.get("GUTENPUB_EFFORT") or DEFAULT_EFFORT
        self._client = anthropic.Anthropic()

    def ask(
        self,
        step: str,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        images: list[bytes] | None = None,
    ) -> Answer:
        import anthropic  # noqa: PLC0415 -- see __init__

        effort = _effort(self.effort)
        if effort is None:
            raise LLMError(f"{step}: effort {self.effort!r} is not one of {', '.join(get_args(Effort))}")
        messages: list[BetaMessageParam] = [{"role": "user", "content": _content(prompt, images)}]
        output_config: BetaOutputConfigParam = {
            "effort": effort,
            "format": {"type": "json_schema", "schema": schema},
        }
        try:
            with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                output_config=output_config,
            ) as stream:
                message = stream.get_final_message()
        except anthropic.APIStatusError as error:
            raise LLMError(f"{step}: API error {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise LLMError(f"{step}: cannot reach the API: {error}") from error
        if message.stop_reason == "refusal":
            raise LLMError(f"{step}: the model declined the request")
        if message.stop_reason == "max_tokens":
            raise LLMError(f"{step}: the answer was cut off (max_tokens)")
        text = next((b.text for b in message.content if b.type == "text"), "")
        return Answer(_parse_answer(step, text), _usage(message.usage))


def _parse_answer(step: str, text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError(f"{step}: the answer is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise LLMError(f"{step}: the answer is not a JSON object")
    return data


def _usage(u: Any) -> Usage:
    """Token counts of one call; cache fields are missing on some responses."""
    return Usage(
        calls=1,
        input_tokens=u.input_tokens or 0,
        output_tokens=u.output_tokens or 0,
        cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
    )


class ScriptedClient:
    """A fake client for tests: returns prepared answers per step, records prompts."""

    def __init__(self, answers: dict[str, list[dict[str, Any]]], model: str = "scripted") -> None:
        self.model = model
        self.answers = {step: list(items) for step, items in answers.items()}
        self.prompts: list[tuple[str, str]] = []
        self.images: list[int] = []

    def ask(
        self,
        step: str,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        images: list[bytes] | None = None,
    ) -> Answer:
        self.prompts.append((step, prompt))
        self.images.append(len(images or []))
        queue = self.answers.get(step) or []
        if not queue:
            raise LLMError(f"{step}: no scripted answer left")
        data = queue.pop(0) if len(queue) > 1 else queue[0]
        return Answer(
            data, Usage(calls=1, input_tokens=len(prompt) // 4, output_tokens=len(json.dumps(data)) // 4)
        )
