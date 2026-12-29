"""Pure request-body / header builders shared across transports.

Transport-free — no ``Session``, no ``httpx.AsyncClient``, no I/O — so these
helpers are reused **verbatim** by the sync services (:mod:`saia_python.chat`,
:mod:`saia_python.arcana`, :mod:`saia_python.completions`,
:mod:`saia_python.responses_api`, :mod:`saia_python.messages`), the async
services (:mod:`saia_python.aio`), and external gateways that assemble the
request themselves (e.g. a proxy that builds its own body to inject a system
prompt, then reuses :func:`apply_arcana_fields` to keep the ARCANA injection
identical to ours).

Keeping the ARCANA injection in ONE place matters: GWDG only routes a request
through the retrieval pipeline when **all three** of ``enable-tools`` + the
``arcana.id`` body field *and* the ``inference-service`` header are present.
Drop any one and the request still returns 200 — but with no retrieval. That
invariant now lives in :func:`apply_arcana_fields` + :func:`arcana_chat_headers`
instead of being retyped at every call site.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ._util import warn_arcana_switch_off

#: The GWDG gateway value that opts a chat request into the ARCANA retrieval
#: pipeline, and into calling MCP servers. Sent as the ``inference-service``
#: header (see :func:`arcana_chat_headers`, :func:`apply_mcp_servers`); without
#: it neither happens.
INFERENCE_SERVICE = "saia-openai-gateway"


def build_chat_body(
    model: str,
    messages: list[dict],
    *,
    temperature: float | None = None,
    top_p: float | None = None,
    max_tokens: int | None = None,
    **kwargs: Any,
) -> dict:
    """Assemble an OpenAI-shaped ``/chat/completions`` request body.

    The sampling knobs are omitted from the body when ``None`` (so the server's
    own defaults apply) rather than being sent as ``null``. Extra ``kwargs`` are
    merged verbatim, letting callers pass ``stop``, ``stream``, ``seed``, etc.
    """
    body: dict = {"model": model, "messages": messages, **kwargs}
    if temperature is not None:
        body["temperature"] = temperature
    if top_p is not None:
        body["top_p"] = top_p
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    return body


def build_completion_body(
    model: str,
    prompt: str | list[str] | list[int] | list[list[int]],
    *,
    max_tokens: int | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    **kwargs: Any,
) -> dict:
    """Assemble a ``/completions`` (raw-text completion) request body.

    ``prompt`` is sent as given: a string, a list of strings (one completion
    each), or token ids. As in :func:`build_chat_body`, the sampling knobs are
    omitted when ``None`` and extra ``kwargs`` (``stop``, ``seed``, ``echo``,
    ``response_format``, …) are merged verbatim.
    """
    body: dict = {"model": model, "prompt": prompt, **kwargs}
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if top_p is not None:
        body["top_p"] = top_p
    return body


def build_response_body(
    model: str,
    input: str | list[dict],
    *,
    instructions: str | None = None,
    max_output_tokens: int | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    **kwargs: Any,
) -> dict:
    """Assemble a ``/responses`` (OpenAI Responses API) request body.

    ``input`` is a string or a list of input items (messages such as
    ``{"role": "user", "content": "…"}``, earlier output items, tool results);
    ``instructions`` is the system prompt. As in :func:`build_chat_body`, the
    knobs are omitted when ``None`` and extra ``kwargs`` (``tools``,
    ``tool_choice``, ``text``, ``reasoning``, …) are merged verbatim.
    """
    body: dict = {"model": model, "input": input, **kwargs}
    if instructions is not None:
        body["instructions"] = instructions
    if max_output_tokens is not None:
        body["max_output_tokens"] = max_output_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if top_p is not None:
        body["top_p"] = top_p
    return body


def build_message_body(
    model: str,
    messages: list[dict],
    max_tokens: int,
    *,
    system: str | list[dict] | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    **kwargs: Any,
) -> dict:
    """Assemble a ``/messages`` (Anthropic Messages format) request body.

    ``max_tokens`` is required: SAIA rejects a body without it. ``system`` is
    the system prompt (a string or a list of ``text`` blocks), which this
    format keeps out of ``messages``. As in :func:`build_chat_body`, the knobs
    are omitted when ``None`` and extra ``kwargs`` (``tools``, ``tool_choice``,
    ``stop_sequences``, …) are merged verbatim.
    """
    body: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        **kwargs,
    }
    if system is not None:
        body["system"] = system
    if temperature is not None:
        body["temperature"] = temperature
    if top_p is not None:
        body["top_p"] = top_p
    return body


def with_arcana_fields(body: dict, arcana_id: str) -> dict:
    """:func:`apply_arcana_fields` without the warning, for the package itself."""
    return {**body, "enable-tools": True, "arcana": {"id": arcana_id}}


def apply_arcana_fields(body: dict, arcana_id: str) -> dict:
    """Return ``body`` with the ARCANA RAG **body** fields injected.

    Adds ``enable-tools: true`` and ``arcana: {"id": arcana_id}``. Returns a
    **new** dict (the input is left unmutated) with the ARCANA fields applied
    last, so they cannot be silently clobbered by an earlier body key. This is
    the body half of the three-part retrieval invariant; pair it with
    :func:`arcana_chat_headers` (or set the ``inference-service`` header
    yourself) for the header half.

    Emits a :class:`FutureWarning`: GWDG switches the ``arcana`` field off in the
    second quarter of 2027 (see :doc:`/arcana_switch_off`).
    """
    warn_arcana_switch_off()
    return with_arcana_fields(body, arcana_id)


def arcana_chat_headers(api_key: str, *, extra: dict | None = None) -> dict:
    """Build the header set for an ARCANA chat call.

    ``Bearer`` auth + ``Accept: application/json`` + the ``inference-service``
    gateway header (the header half of the retrieval invariant). ``extra`` is
    merged last, so a caller can add a correlation id (e.g. ``X-Request-ID``)
    without losing the required headers.
    """
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "inference-service": INFERENCE_SERVICE,
    }
    if extra:
        headers.update(extra)
    return headers


def apply_mcp_servers(
    body: dict, mcp_servers: Sequence[str] | None
) -> tuple[dict, dict | None]:
    """Let the model call the tools of ``mcp_servers`` in this chat request.

    Returns the body with ``mcp-servers`` and ``enable-tools`` set, and the
    header that sends it through the gateway which calls the servers. Without
    that header SAIA answers as if no server had been named. ``None`` or an
    empty list returns the body unchanged and no headers.

    Raises:
        TypeError: If ``mcp_servers`` is not a list of URL strings, the only
            form SAIA takes.
        ValueError: If the body also holds function ``tools`` or a
            ``response_format``. SAIA ignores both next to MCP servers, without
            an error (seen 2026-12-29).
    """
    if mcp_servers is None:
        return body, None
    if isinstance(mcp_servers, str) or not all(
        isinstance(url, str) for url in mcp_servers
    ):
        raise TypeError(
            "mcp_servers must be a list of URL strings, e.g. "
            "['https://mcp.example.com/mcp']. SAIA takes no settings per server, "
            "so none for an Authorization header either."
        )
    if not mcp_servers:
        return body, None
    ignored = [
        name
        for name, given in (
            ("response_format", body.get("response_format") is not None),
            (
                "function tools",
                any(tool.get("type") == "function" for tool in body.get("tools") or ()),
            ),
        )
        if given
    ]
    if ignored:
        raise ValueError(
            f"SAIA ignores {' and '.join(ignored)} in a request with mcp_servers "
            "(seen 2026-12-29). Send them in separate requests."
        )
    return (
        {**body, "enable-tools": True, "mcp-servers": list(mcp_servers)},
        {"inference-service": INFERENCE_SERVICE},
    )
