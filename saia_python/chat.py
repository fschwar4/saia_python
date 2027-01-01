"""Chat service — completions and streaming."""

from __future__ import annotations

from collections.abc import Sequence
from functools import cached_property
from typing import TYPE_CHECKING, Any, TypeVar, cast

from ._http import GENERATION_TIMEOUT, RetryPolicy, Timeout
from ._payloads import apply_mcp_servers, build_chat_body
from ._service import Service
from ._streaming import SSEStream
from .arcana_references import drop_empty_references
from .structured import ModelT, parse_structured, response_format_for

#: The route of the chat completions, for the sync and the async service.
CHAT_ROUTE = "/chat/completions"

_Result = TypeVar("_Result")


def finish_chat_result(result: _Result, mcp_servers: Sequence[str] | None) -> _Result:
    """Tidy what ``/chat/completions`` answered, sync and async alike.

    A non-streamed answer to a request with ``mcp_servers`` loses its empty
    ``References:`` block (see
    :func:`~saia_python.arcana_references.drop_empty_references`). A stream
    carries none, and other answers are returned as they are.
    """
    if mcp_servers and isinstance(result, dict):
        drop_empty_references(result)
    return result


class ChatCompletions:
    """``client.chat.completions``: send chat completions with :meth:`create`.

    ``client.chat.completions.create(...)`` is the OpenAI SDK's call form, so
    the native call and ``client.openai.chat.completions.create(...)`` differ
    by one word. Calling the object itself, ``client.chat.completions(...)``,
    does the same as :meth:`create`; that older form keeps working.

    The object keeps nothing but its :class:`ChatService` and reads the
    session, base URL and retry policy from it on every call.

    Args:
        service: The chat service whose session, base URL and retry policy
            the calls use.
    """

    def __init__(self, service: ChatService):
        self._service = service

    def create(
        self,
        model: str,
        messages: list[dict],
        *,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        mcp_servers: Sequence[str] | None = None,
        retry: RetryPolicy | bool | None = None,
        timeout: Timeout = GENERATION_TIMEOUT,
        **kwargs: Any,
    ) -> dict | SSEStream:
        """Send a chat completion request.

        Read the answer with :func:`~saia_python.text_of`, a reasoning model's
        thinking with :func:`~saia_python.reasoning_of` and the token counts
        with :func:`~saia_python.usage_of`. For a stream,
        :func:`~saia_python.iter_text` yields the text and its iterator's
        :attr:`~saia_python.TextIterator.usage` holds the counts.

        Args:
            model: Model identifier (e.g. ``"qwen3-30b-a3b-instruct-2507"``).
            messages: List of message dicts with ``"role"`` and ``"content"`` keys.
            temperature: Sampling temperature (0–2).
            top_p: Nucleus sampling parameter (0–1).
            max_tokens: Maximum tokens to generate.
            stream: If ``True``, return an :class:`SSEStream` of chunk dicts.
            mcp_servers: URLs of public MCP servers whose tools the model may
                call while it answers, e.g. ``["https://mcp.deepwiki.com/mcp"]``.
                SAIA calls them, so what the model sends there leaves GWDG. Not
                together with function ``tools`` or ``response_format``, which
                SAIA would ignore. See :ref:`mcp-servers`.
            retry: Overrides the service's rate-limit retry policy for this
                call (``False`` fails fast on a 429).
            timeout: Seconds, or ``(connect, read)`` seconds, to wait for the
                server; ``None`` waits forever. The connect part also covers
                sending the request, the read part is the longest silence, not
                the length of the whole answer. A server that stays silent raises
                :class:`requests.exceptions.ReadTimeout`.
            **kwargs: Additional parameters forwarded to the API, e.g.
                ``reasoning_effort="low"`` for a reasoning model. Which levels a
                model accepts differs, see :ref:`reasoning-models`.

        Returns:
            When ``stream=False``: the API response dict, with an extra
            ``"_rate_limits"`` key — a JSON-serializable dict of the current
            rate-limit headers (see :class:`~saia_python.RateLimitInfo`).
            When ``stream=True``: an ``SSEStream`` — iterate it for the
            response chunks; its ``rate_limits`` attribute exposes the same
            dict (available immediately, from the response headers).

        Raises:
            TypeError: ``mcp_servers`` is not a list of URL strings.
            ValueError: ``mcp_servers`` comes with function ``tools`` or a
                ``response_format``.
        """
        body, headers = apply_mcp_servers(
            build_chat_body(
                model,
                messages,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
                **kwargs,
            ),
            mcp_servers,
        )
        result = self._service._generate(
            CHAT_ROUTE,
            body,
            headers=headers,
            stream=stream,
            retry=retry,
            timeout=timeout,
        )
        return finish_chat_result(result, mcp_servers)

    # Calling the object is the same as create. Type checkers see create's
    # signature; at runtime create is looked up on each call, so a test that
    # patches create also catches the call form client.chat.completions(...).
    if TYPE_CHECKING:
        __call__ = create
    else:

        def __call__(self, *args, **kwargs):
            return self.create(*args, **kwargs)

    def __repr__(self) -> str:
        return f"ChatCompletions(base_url={self._service._base_url!r})"


class ChatService(Service):
    """Access the ``/chat/completions`` endpoint.

    Send a chat completion with ``completions.create(...)`` (see
    :class:`ChatCompletions`), or get the answer as a validated Pydantic model
    with :meth:`completions_structured`.

    Args:
        session: A :class:`requests.Session` with auth headers configured.
        base_url: The SAIA API base URL.
        retry: The service's rate-limit :class:`~saia_python.RetryPolicy`
            (``None`` gives the defaults, ``False`` disables retry).
    """

    @cached_property
    def completions(self) -> ChatCompletions:
        """The chat completions; send a request with :meth:`~ChatCompletions.create`.

        The object is built on first access and then kept on the service, so
        ``client.chat.completions`` returns the same object every time, and a
        test can replace it with ``patch.object(client.chat, "completions", …)``.
        To mock the calls instead, patch its ``create``; that catches the call
        form ``client.chat.completions(...)`` and :meth:`completions_structured`
        too.
        """
        return ChatCompletions(self)

    def completions_structured(
        self,
        model: str,
        messages: list[dict],
        response_model: type[ModelT],
        *,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        retry: RetryPolicy | bool | None = None,
        **kwargs: Any,
    ) -> ModelT:
        """Send a chat completion and return the answer as a validated model.

        Sends ``response_model``'s JSON Schema as the ``response_format`` (see
        :func:`~saia_python.response_format_for`), which SAIA enforces on the
        server, then validates the answer into an instance (see
        :func:`~saia_python.parse_structured`). Non-streaming only. To keep the
        raw response too (``usage``, ``_rate_limits``), call those two helpers
        around :meth:`completions.create <ChatCompletions.create>` yourself.

        Args:
            model: Model identifier (e.g. ``"qwen3-30b-a3b-instruct-2507"``).
            messages: List of message dicts with ``"role"`` and ``"content"`` keys.
                SAIA uses the schema only to constrain the output and does not
                add it to the prompt, so say what each field should hold.
            response_model: The Pydantic v2 model class the answer must match.
            temperature: Sampling temperature (0–2).
            top_p: Nucleus sampling parameter (0–1).
            max_tokens: Maximum tokens to generate. Reasoning models think
                before they answer, so leave room, or turn thinking off where
                the chat template allows it (e.g. Qwen:
                ``chat_template_kwargs={"enable_thinking": False}``).
            retry: Overrides the service's rate-limit retry policy for this
                call, as in :meth:`completions.create <ChatCompletions.create>`.
            **kwargs: Additional parameters forwarded to the API.

        Returns:
            An instance of ``response_model``.

        Raises:
            StructuredOutputError: The response holds no answer that validates,
                e.g. because the token budget ran out (``finish_reason`` is
                ``"length"``). The error keeps the full response, ``usage``
                included.
        """
        response = self.completions.create(
            model,
            messages,
            temperature=temperature,
            top_p=top_p,
            max_tokens=max_tokens,
            stream=False,
            retry=retry,
            response_format=response_format_for(response_model),
            **kwargs,
        )
        return parse_structured(cast(dict, response), response_model)
