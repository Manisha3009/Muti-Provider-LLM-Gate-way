"""Schemas for the unified chat endpoint and saved conversations."""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

MAX_PROMPT_CHARS = 200_000

PromptText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_PROMPT_CHARS)
]
SystemText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20_000)]
ModelName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
SlugName = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=40)]


class InputMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: PromptText


class ChatCompletionRequest(BaseModel):
    """Send either `messages` (the full conversation) or `prompt` (one user message)."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "provider": "groq",
                    "model": "llama-3.3-70b-versatile",
                    "messages": [{"role": "user", "content": "Explain an LLM gateway briefly."}],
                }
            ]
        }
    )

    provider: SlugName | None = Field(
        default=None, description="Provider slug. Optional if the model name includes it."
    )
    model: ModelName | None = Field(
        default=None,
        description="Model ID, with or without a provider prefix such as `groq/`. "
        "Leave out to use the provider's default model.",
    )
    messages: list[InputMessage] | None = Field(default=None, min_length=1, max_length=500)
    prompt: PromptText | None = None
    system_prompt: SystemText | None = Field(
        default=None, description="Instructions for the model. Used together with `prompt`."
    )
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    max_completion_tokens: int | None = Field(
        default=None, ge=1, le=1_000_000, description="Accepted as another name for `max_tokens`."
    )
    session_id: str | None = Field(
        default=None, max_length=32, description="Continue a saved conversation."
    )
    save_session: bool = Field(
        default=False, description="Save this exchange as a new conversation."
    )
    fallbacks: list[ModelName] | None = Field(
        default=None,
        max_length=3,
        description="Models to try, in order, if the first provider cannot answer, written as "
        "`provider/model`. Leave out to use the backup model from Settings, or send an empty "
        "list for no backup.",
    )
    stream: Literal[False] = Field(
        default=False, description="Streaming is not supported; responses arrive complete."
    )

    @model_validator(mode="after")
    def _check_input_style(self) -> ChatCompletionRequest:
        if (self.messages is None) == (self.prompt is None):
            raise ValueError("Send either 'messages' or 'prompt', and not both.")
        if self.messages is not None:
            if self.session_id or self.save_session or self.system_prompt:
                raise ValueError(
                    "'session_id', 'save_session' and 'system_prompt' work with 'prompt', "
                    "not with 'messages'."
                )
            if self.messages[-1].role != "user":
                raise ValueError("The last message must come from the user.")
        if self.max_tokens is None:
            self.max_tokens = self.max_completion_tokens
        return self


class ReplyMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    content: str


class Choice(BaseModel):
    index: int = 0
    message: ReplyMessage
    finish_reason: str


class TokenUsage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletionResponse(BaseModel):
    """The same shape for every provider, compatible with the OpenAI format."""

    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    provider: str
    model: str
    choices: list[Choice]
    usage: TokenUsage
    latency_ms: int
    session_id: str | None = None
    fallback_from: str | None = Field(
        default=None, description="The model that was asked first, if a backup answered."
    )
    warnings: list[str] = []


class SessionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    provider_slug: str
    model_id: str
    system_prompt: str | None
    created_at: dt.datetime
    updated_at: dt.datetime


class StoredMessage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    provider_slug: str | None
    model_id: str | None
    finish_reason: str | None
    total_tokens: int | None
    latency_ms: int | None
    created_at: dt.datetime


class SessionDetail(SessionSummary):
    messages: list[StoredMessage]


class SessionRename(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
