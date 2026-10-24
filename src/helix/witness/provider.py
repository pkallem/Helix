"""The model behind the check. Anything with a method ``complete`` will do."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Prompt:
    system: str  # the same for every check
    stable: str  # often the same as last time; worth caching together with ``system``
    text: str  # new every time
    schema: dict[str, Any]  # JSON schema of the answer
    max_tokens: int

    @property
    def size(self) -> int:
        """Bytes of everything that is sent. A token is at least one byte."""
        return len("".join((self.system, self.stable, self.text, repr(self.schema))).encode(errors="replace"))


@dataclass(frozen=True)
class Usage:
    input: int = 0  # neither written to a cache nor read from one
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0


@dataclass(frozen=True)
class Reply:
    text: str  # JSON according to the schema
    usage: Usage = field(default_factory=Usage)
    problem: str = ""  # why the text cannot be used: cut off, refused, ...


class ProviderError(RuntimeError):
    """No reply. ``billed=False`` only if the provider certainly charged nothing: the reservation is then given back."""

    def __init__(self, message: str, billed: bool = True, retry: bool = False):
        super().__init__(message)
        self.billed, self.retry = billed, retry


class Provider(Protocol):
    def complete(self, prompt: Prompt) -> Reply:
        """One request. No retries in here: each attempt has to be paid from its own reservation."""
        ...


class AnthropicProvider:
    """Claude through the official SDK, which has to be installed: ``pip install anthropic``.

    Credentials are found by the SDK itself in this process's environment. They are not passed on to anything."""

    def __init__(self, model: str, effort: str = "low", timeout: float = 300, client: Any = None):
        self.model, self.effort, self.timeout, self._client = model, effort, timeout, client

    def complete(self, prompt: Prompt) -> Reply:
        try:
            import anthropic
        except ImportError:
            raise ProviderError("the package 'anthropic' is not installed; pip install 'helix[witness]'", billed=False) from None

        cached = {"cache_control": {"type": "ephemeral"}}
        content = [{"type": "text", "text": prompt.stable, **cached}] if prompt.stable else []
        try:
            if self._client is None:
                self._client = anthropic.Anthropic(max_retries=0, timeout=self.timeout)
            r = self._client.messages.create(
                model=self.model, max_tokens=prompt.max_tokens,
                system=[{"type": "text", "text": prompt.system, **cached}],
                messages=[{"role": "user", "content": [*content, {"type": "text", "text": prompt.text}]}],
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": prompt.schema}},
            )
        except anthropic.APIStatusError as e:  # an error response is not charged
            again = e.status_code in (408, 409, 429) or e.status_code >= 500
            raise ProviderError(f"the provider answered with HTTP {e.status_code}", billed=False, retry=again) from None
        except anthropic.APIConnectionError as e:  # the answer may have been lost on its way, and charged
            raise ProviderError(f"no answer from the provider ({type(e).__name__})", retry=True) from None
        except anthropic.AnthropicError as e:  # for example no credentials
            raise ProviderError(f"the request could not be made ({type(e).__name__})", billed=False) from None
        u = r.usage
        usage = Usage(u.input_tokens, u.output_tokens, u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0)
        text = "".join(b.text for b in r.content if b.type == "text")
        return Reply(text, usage, "" if r.stop_reason == "end_turn" else f"the model stopped early: {r.stop_reason}")
