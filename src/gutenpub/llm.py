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
from typing import Any, Protocol

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "high"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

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
    },
    "required": ["book_yaml", "notes", "dismissed"],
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
                    "about": {"type": "string", "description": "The hint or question, starting with its source lines."},
                    "decision": {"type": "string", "enum": ["accepted", "issue"]},
                    "reason": {"type": "string"},
                },
                "required": ["about", "decision", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["issues", "answers"],
    "additionalProperties": False,
}


class LLMError(Exception):
    pass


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

    def ask(self, step: str, system: str, prompt: str, schema: dict, images: list[bytes] | None = None) -> Answer: ...


def prompt_text(name: str) -> str:
    return resources.files("gutenpub.prompts").joinpath(f"{name}.md").read_text(encoding="utf-8")


def render(name: str, **values: str) -> str:
    text = prompt_text(name)
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def system_prompt() -> str:
    from gutenpub.config import json_schema

    return prompt_text("system") + json.dumps(json_schema(), ensure_ascii=False, separators=(",", ":"))


class AnthropicClient:
    """Claude through the official SDK. Credentials come from the environment
    (ANTHROPIC_API_KEY, or an `ant auth login` profile)."""

    def __init__(self, model: str | None = None, effort: str | None = None) -> None:
        import anthropic

        self.model = model or os.environ.get("GUTENPUB_MODEL") or DEFAULT_MODEL
        self.effort = effort or os.environ.get("GUTENPUB_EFFORT") or DEFAULT_EFFORT
        self._client = anthropic.Anthropic()

    def ask(self, step: str, system: str, prompt: str, schema: dict, images: list[bytes] | None = None) -> Answer:
        import anthropic

        content: str | list[dict] = prompt
        if images:  # images first, then the question about them
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(image).decode("ascii")}}
                for image in images
            ] + [{"type": "text", "text": prompt}]

        try:
            with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=64000,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": content}],
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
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
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise LLMError(f"{step}: the answer is not valid JSON: {error}") from error
        u = message.usage
        usage = Usage(
            calls=1,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        return Answer(data, usage)


class ScriptedClient:
    """A fake client for tests: returns prepared answers per step, records prompts."""

    def __init__(self, answers: dict[str, list[dict]], model: str = "scripted") -> None:
        self.model = model
        self.answers = {step: list(items) for step, items in answers.items()}
        self.prompts: list[tuple[str, str]] = []
        self.images: list[int] = []

    def ask(self, step: str, system: str, prompt: str, schema: dict, images: list[bytes] | None = None) -> Answer:
        self.prompts.append((step, prompt))
        self.images.append(len(images or []))
        queue = self.answers.get(step) or []
        if not queue:
            raise LLMError(f"{step}: no scripted answer left")
        data = queue.pop(0) if len(queue) > 1 else queue[0]
        return Answer(data, Usage(calls=1, input_tokens=len(prompt) // 4, output_tokens=len(json.dumps(data)) // 4))
