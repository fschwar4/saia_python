"""Async client for the GWDG SAIA platform — the ``httpx`` twin of the sync API.

Requires the ``[async]`` extra::

    pip install saia-python[async]

Usage mirrors :class:`~saia_python.SAIAClient`, with ``await`` on the network
calls and ``async for`` over a stream::

    from saia_python.aio import AsyncSAIAClient

    async with AsyncSAIAClient() as client:
        # non-streaming RAG chat
        answer = await client.arcana.chat(
            model="deepseek-v4-flash-0731",
            messages=[{"role": "user", "content": "..."}],
            arcana_id="owner/kb",
        )
        # streaming plain chat
        stream = await client.chat.completions.create(
            model="...", messages=[...], stream=True,
        )
        async for chunk in stream:
            ...

**Scope.** The async layer covers the **data plane** — chat completions,
raw-text completions, the Responses API, the Messages API and ARCANA RAG chat
(streaming + non-streaming), the rate-limit
:class:`~saia_python.RetryPolicy` as a per-call ``retry`` keyword, rate-limit
surfacing, and an informative 429 error when retry is off — plus the
lightweight read-only control-plane calls (``models``, arcana
``version``/``heartbeat``/``list``/``get``, ``health_check``). File
management (upload / index / sync), voice transcription, and document
conversion stay **sync-only** on :class:`~saia_python.SAIAClient`: batch/admin
work with blocking file I/O and no concurrency benefit. See
``docs/adr/0007-native-async-transport.md``.

The retry semantics are identical to the sync path (same
:class:`~saia_python.RetryPolicy`, ``_plan``, jitter — imported, not copied), so
the two transports cannot drift.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from functools import cached_property
from typing import TYPE_CHECKING, Any, cast

from ._async_http import aexecute, apost_chat_completion, apost_generation
from ._async_streaming import AsyncSSEStream
from ._http import RetryPolicy, coerce_retry, resolve_retry
from ._payloads import (
    apply_mcp_servers,
    arcana_chat_headers,
    build_chat_body,
    build_completion_body,
    build_message_body,
    build_response_body,
    with_arcana_fields,
)
from ._util import health_report, warn_arcana_switch_off
from .arcana_references import drop_empty_references
from .auth import resolve_credentials
from .exceptions import raise_for_status
from .models import probe_model_id
from .rate_limits import RateLimitInfo, parse_rate_limits
from .structured import ModelT, parse_structured, response_format_for

if TYPE_CHECKING:
    import httpx

log = logging.getLogger(__name__)

_ARCANA_PATH = "/arcanas/api/v1"

# Data-plane default: a long read so a legitimately slow RAG/chat answer (which
# can run for minutes) is not truncated. The read-only control-plane calls pass
# their own short per-request cap instead. Mirrors the sync split (the chat path
# is exempt from the control-plane timeout). httpx wants a float/httpx.Timeout,
# not the requests-style (connect, read) tuple, so these are plain floats.
_DATA_PLANE_READ_TIMEOUT = 300.0
_CONTROL_PLANE_TIMEOUT = 60.0

__all__ = [
    "AsyncSAIAClient",
    "AsyncChatService",
    "AsyncChatCompletions",
    "AsyncCompletionsService",
    "AsyncResponsesService",
    "AsyncMessagesService",
    "AsyncArcanaService",
    "AsyncModelsService",
    "AsyncSSEStream",
    "aexecute",
    "apost_generation",
    "apost_chat_completion",
]


def _require_httpx() -> Any:
    """Import ``httpx`` or raise a pointed error naming the ``[async]`` extra."""
    try:
        import httpx
    except ImportError as exc:  # pragma: no cover - trivial import guard
        raise ImportError(
            "The async client requires the optional 'httpx' dependency. "
            "Install it with:\n    pip install saia-python[async]"
        ) from exc
    return httpx


class AsyncChatCompletions:
    """Async ``client.chat.completions``: send chat completions with :meth:`create`.

    The twin of :class:`~saia_python.chat.ChatCompletions`:
    ``await client.chat.completions.create(...)``. Calling the object itself,
    ``await client.chat.completions(...)``, does the same; that older form
    keeps working.
    """

    def __init__(self, service: AsyncChatService):
        self._service = service

    async def create(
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
        **kwargs: Any,
    ) -> dict | AsyncSSEStream:
        """Send a chat completion request. See :meth:`ChatCompletions.create
        <saia_python.chat.ChatCompletions.create>`.

        With ``stream=False`` returns the response dict (plus a ``_rate_limits``
        key); with ``stream=True`` returns an :class:`AsyncSSEStream` to iterate,
        e.g. with :func:`~saia_python.aiter_text`. ``retry`` overrides the
        service policy for this call (``False`` fails fast on a 429 with an
        informative :class:`~saia_python.RateLimitError`). ``mcp_servers`` lets
        the model call public MCP servers, as in the sync method.
        """
        service = self._service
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
        result = await apost_generation(
            service._client,
            f"{service._base_url}/chat/completions",
            body,
            headers=headers,
            stream=stream,
            policy=resolve_retry(service._retry, retry),
        )
        if mcp_servers and isinstance(result, dict):
            drop_empty_references(result)
        return result

    # As in ChatCompletions: type checkers see create's signature, and at
    # runtime create is looked up on each call. The call returns create's
    # coroutine, so ``await client.chat.completions(...)`` works as before.
    if TYPE_CHECKING:
        __call__ = create
    else:

        def __call__(self, *args, **kwargs):
            return self.create(*args, **kwargs)

    def __repr__(self) -> str:
        return f"AsyncChatCompletions(base_url={self._service._base_url!r})"


class AsyncChatService:
    """Async access to ``/chat/completions`` (the twin of :class:`~saia_python.chat.ChatService`)."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        *,
        retry: RetryPolicy | bool | None = None,
    ):
        self._client = client
        self._base_url = base_url
        self._retry = coerce_retry(retry)

    @cached_property
    def completions(self) -> AsyncChatCompletions:
        """The chat completions; send a request with :meth:`~AsyncChatCompletions.create`.

        Built on first access and kept on the service, as
        :attr:`ChatService.completions
        <saia_python.chat.ChatService.completions>` is.
        """
        return AsyncChatCompletions(self)

    async def completions_structured(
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
        """Return the answer as a validated ``response_model`` instance.

        See :meth:`ChatService.completions_structured
        <saia_python.chat.ChatService.completions_structured>`; raises
        :class:`~saia_python.StructuredOutputError` when there is no answer
        that validates.
        """
        response = await self.completions.create(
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

    def __repr__(self) -> str:
        return f"AsyncChatService(base_url={self._base_url!r})"


class AsyncCompletionsService:
    """Async access to ``/completions`` (the twin of :class:`~saia_python.completions.CompletionsService`)."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        *,
        retry: RetryPolicy | bool | None = None,
    ):
        self._client = client
        self._base_url = base_url
        self._retry = coerce_retry(retry)

    async def create(
        self,
        model: str,
        prompt: str | list[str] | list[int] | list[list[int]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        stream: bool = False,
        retry: RetryPolicy | bool | None = None,
        **kwargs: Any,
    ) -> dict | AsyncSSEStream:
        """Complete a prompt as raw text. See :meth:`CompletionsService.create
        <saia_python.completions.CompletionsService.create>`.

        With ``stream=False`` returns the response dict (plus a ``_rate_limits``
        key); with ``stream=True`` returns an :class:`AsyncSSEStream` to iterate,
        e.g. with :func:`~saia_python.aiter_text`. Set ``max_tokens``: SAIA
        stops after 16 tokens without it.
        """
        body = build_completion_body(
            model,
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            **kwargs,
        )
        return await apost_generation(
            self._client,
            f"{self._base_url}/completions",
            body,
            stream=stream,
            policy=resolve_retry(self._retry, retry),
        )

    def __repr__(self) -> str:
        return f"AsyncCompletionsService(base_url={self._base_url!r})"


class AsyncResponsesService:
    """Async access to ``/responses`` (the twin of :class:`~saia_python.responses_api.ResponsesService`).

    As of 2026-11-20, GWDG's documentation does not list the route; the sync
    class says what SAIA supports there.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        *,
        retry: RetryPolicy | bool | None = None,
    ):
        self._client = client
        self._base_url = base_url
        self._retry = coerce_retry(retry)

    async def create(
        self,
        model: str,
        input: str | list[dict],
        *,
        instructions: str | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        stream: bool = False,
        retry: RetryPolicy | bool | None = None,
        **kwargs: Any,
    ) -> dict | AsyncSSEStream:
        """Create a response. See :meth:`ResponsesService.create
        <saia_python.responses_api.ResponsesService.create>`.

        With ``stream=False`` returns the response dict (plus a ``_rate_limits``
        key); with ``stream=True`` returns an :class:`AsyncSSEStream` of event
        dicts to iterate, e.g. with :func:`~saia_python.aiter_text`.
        """
        body = build_response_body(
            model,
            input,
            instructions=instructions,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            top_p=top_p,
            **kwargs,
        )
        return await apost_generation(
            self._client,
            f"{self._base_url}/responses",
            body,
            stream=stream,
            policy=resolve_retry(self._retry, retry),
        )

    def __repr__(self) -> str:
        return f"AsyncResponsesService(base_url={self._base_url!r})"


class AsyncMessagesService:
    """Async access to ``/messages`` (the twin of :class:`~saia_python.messages.MessagesService`).

    As of 2026-11-22, GWDG's documentation does not list the route; the sync
    class says what SAIA supports there.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        *,
        retry: RetryPolicy | bool | None = None,
    ):
        self._client = client
        self._base_url = base_url
        self._retry = coerce_retry(retry)

    async def create(
        self,
        model: str,
        messages: list[dict],
        max_tokens: int,
        *,
        system: str | list[dict] | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        stream: bool = False,
        retry: RetryPolicy | bool | None = None,
        **kwargs: Any,
    ) -> dict | AsyncSSEStream:
        """Create a message. See :meth:`MessagesService.create
        <saia_python.messages.MessagesService.create>`.

        With ``stream=False`` returns the response dict (plus a ``_rate_limits``
        key); with ``stream=True`` returns an :class:`AsyncSSEStream` of event
        dicts to iterate, e.g. with :func:`~saia_python.aiter_text`.
        """
        body = build_message_body(
            model,
            messages,
            max_tokens,
            system=system,
            temperature=temperature,
            top_p=top_p,
            **kwargs,
        )
        return await apost_generation(
            self._client,
            f"{self._base_url}/messages",
            body,
            stream=stream,
            policy=resolve_retry(self._retry, retry),
        )

    def __repr__(self) -> str:
        return f"AsyncMessagesService(base_url={self._base_url!r})"


class AsyncArcanaService:
    """Async access to the ARCANA data plane + read-only control plane.

    Covers RAG :meth:`chat` (the point of the async layer) plus the cheap
    read-only management calls (:meth:`version`, :meth:`heartbeat`,
    :meth:`user_info`, :meth:`list`, :meth:`get`). Uploads, indexing, and
    directory sync stay on the sync :class:`~saia_python.arcana.ArcanaService`.

    .. warning::

       GWDG switches this API off in the second quarter of 2027. Creating the
       service emits a :class:`FutureWarning`; see :doc:`/arcana_switch_off`.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str,
        *,
        timeout: float | None = _CONTROL_PLANE_TIMEOUT,
        retry: RetryPolicy | bool | None = None,
    ):
        warn_arcana_switch_off()
        self._client = client
        self._base_url = base_url
        self._arcana_base = f"{base_url}{_ARCANA_PATH}"
        self._api_key = api_key
        self._timeout = timeout
        self._retry = coerce_retry(retry)

    def _headers(self, **extra: str) -> dict:
        # Control plane uses the raw key (no Bearer prefix), unlike chat().
        return {"Authorization": self._api_key, "Accept": "application/json", **extra}

    async def chat(
        self,
        model: str,
        messages: list[dict],
        arcana_id: str,
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        retry: RetryPolicy | bool | None = None,
        api_key: str | None = None,
        extra_headers: dict | None = None,
        **kwargs: Any,
    ) -> dict | AsyncSSEStream:
        """Chat with RAG context from an arcana (async twin of :meth:`ArcanaService.chat`).

        The three-part ARCANA injection (``enable-tools`` + ``arcana.id`` body
        fields and the ``inference-service`` header) comes from the shared
        :func:`~saia_python._payloads.with_arcana_fields` /
        :func:`~saia_python._payloads.arcana_chat_headers`, so it matches the
        sync :meth:`ArcanaService.chat`. One deliberate difference: the injection
        is applied **last**, so the retrieval fields cannot be disabled by a
        stray caller key (the sync path lets a ``**kwargs`` override win), so
        retrieval cannot be switched off by accident.

        Args:
            api_key: Override the instance key for this call — lets one pooled
                async client serve many users (each request authenticated
                separately), which a shared multi-user gateway needs.
            extra_headers: Extra headers merged into the request (e.g. an
                ``X-Request-ID`` for cross-referencing upstream logs).
        """
        body = with_arcana_fields(
            build_chat_body(
                model,
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            ),
            arcana_id,
        )
        headers = arcana_chat_headers(api_key or self._api_key, extra=extra_headers)
        return await apost_generation(
            self._client,
            f"{self._base_url}/chat/completions",
            body,
            headers=headers,
            stream=stream,
            policy=resolve_retry(self._retry, retry),
        )

    async def _get_json(
        self, url: str, *, timeout: Any = None, retry: Any = None
    ) -> Any:
        resp = await aexecute(
            self._client,
            "get",
            url,
            policy=resolve_retry(self._retry, retry),
            idempotent=True,
            headers=self._headers(),
            timeout=timeout if timeout is not None else self._timeout,
        )
        raise_for_status(resp)
        return resp.json()

    async def version(self) -> str:
        """Return the ARCANA API version string."""
        data = await self._get_json(f"{self._arcana_base}/version")
        return data.get("version", "") if isinstance(data, dict) else str(data)

    async def heartbeat(self) -> bool:
        """Return ``True`` if the ARCANA backend answers 204 (fast, no retry)."""
        return await self._heartbeat_error() is None

    async def _heartbeat_error(self) -> str | None:
        """Say why the heartbeat failed, e.g. ``"HTTP 502"``; ``None`` if it is fine."""
        try:
            resp = await aexecute(
                self._client,
                "get",
                f"{self._arcana_base}/heartbeat",
                policy=coerce_retry(False),
                idempotent=True,
                headers=self._headers(),
                timeout=10.0,
            )
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"
        return None if resp.status_code == 204 else f"HTTP {resp.status_code}"

    async def user_info(self) -> dict:
        """Return the current user's profile + arcana statistics."""
        return await self._get_json(f"{self._arcana_base}/user/me")

    async def list(self) -> list[dict]:
        """List the caller's arcanas."""
        return await self._get_json(f"{self._arcana_base}/arcana/")

    async def get(self, name: str) -> dict:
        """Get one arcana by name (accepts ``owner/name`` or ``name``)."""
        from urllib.parse import quote

        from .arcana import extract_arcana_name

        short = extract_arcana_name(name)
        return await self._get_json(f"{self._arcana_base}/arcana/{quote(short)}")

    def __repr__(self) -> str:
        return f"AsyncArcanaService(base_url={self._base_url!r})"


class AsyncModelsService:
    """Async model listing (read-only twin of :class:`~saia_python.models.ModelsService`)."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        *,
        timeout: float | None = _CONTROL_PLANE_TIMEOUT,
    ):
        self._client = client
        self._base_url = base_url
        self._timeout = timeout

    async def list_raw(self) -> dict:
        """Return the raw ``GET /models`` payload."""
        # Cap the read at the control-plane timeout (not the client-wide
        # data-plane read, which is long for chat) so a wedged /models probe
        # fails fast instead of hanging — mirrors the sync ModelsService.
        resp = await self._client.get(f"{self._base_url}/models", timeout=self._timeout)
        raise_for_status(resp)
        return resp.json()

    async def list(self) -> list[dict]:
        """Return the list of model dicts (unwrapping the ``{"data": [...]}``)."""
        payload = await self.list_raw()
        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
            return payload["data"]
        return payload if isinstance(payload, list) else []

    async def list_ids(self) -> list[str]:
        """Return the model id strings, de-duplicated in first-seen order.

        Coalesces the same id keys as the sync :meth:`ModelsService.list_ids`
        (``id`` / ``modelId`` / ``model_id`` / ``model`` / ``name`` /
        ``model_name``) so a non-OpenAI-shaped gateway payload still yields ids.
        """
        seen: dict[str, None] = {}
        for model in await self.list():
            if not isinstance(model, dict):
                continue
            mid = (
                model.get("id")
                or model.get("modelId")
                or model.get("model_id")
                or model.get("model")
                or model.get("name")
                or model.get("model_name")
            )
            if isinstance(mid, str) and mid:
                seen.setdefault(mid, None)
        return list(seen)

    def __repr__(self) -> str:
        return f"AsyncModelsService(base_url={self._base_url!r})"


class AsyncSAIAClient:
    """Async, connection-pooled client for the SAIA data plane.

    Owns one ``httpx.AsyncClient`` (shared across services for connection
    pooling). Use it as an async context manager so the pool is closed::

        async with AsyncSAIAClient() as client:
            await client.chat.completions.create(model="...", messages=[...])

    Credential + base-URL resolution is identical to
    :class:`~saia_python.SAIAClient` (delegated to the same
    :func:`~saia_python.auth.resolve_credentials`).
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        key_file: str | None = None,
        *,
        timeout: Any = None,
        retry: RetryPolicy | bool | None = None,
    ):
        httpx = _require_httpx()
        self._api_key, self._base_url = resolve_credentials(api_key, base_url, key_file)
        self._retry = coerce_retry(retry)
        if timeout is None:
            timeout = httpx.Timeout(
                connect=10.0, read=_DATA_PLANE_READ_TIMEOUT, write=10.0, pool=10.0
            )
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Accept": "application/json",
            },
        )
        self._chat: AsyncChatService | None = None
        self._completions: AsyncCompletionsService | None = None
        self._responses: AsyncResponsesService | None = None
        self._messages: AsyncMessagesService | None = None
        self._arcana: AsyncArcanaService | None = None
        self._models: AsyncModelsService | None = None
        # The model get_rate_limits() probes with, once looked up.
        self._probe_model: str | None = None

    @property
    def chat(self) -> AsyncChatService:
        """Async chat completions service."""
        if self._chat is None:
            self._chat = AsyncChatService(
                self._client, self._base_url, retry=self._retry
            )
        return self._chat

    @property
    def completions(self) -> AsyncCompletionsService:
        """Async raw-text completions service (``/completions``)."""
        if self._completions is None:
            self._completions = AsyncCompletionsService(
                self._client, self._base_url, retry=self._retry
            )
        return self._completions

    @property
    def responses(self) -> AsyncResponsesService:
        """Async Responses API service (``/responses``; not in GWDG's docs)."""
        if self._responses is None:
            self._responses = AsyncResponsesService(
                self._client, self._base_url, retry=self._retry
            )
        return self._responses

    @property
    def messages(self) -> AsyncMessagesService:
        """Async Messages API service (``/messages``; not in GWDG's docs)."""
        if self._messages is None:
            self._messages = AsyncMessagesService(
                self._client, self._base_url, retry=self._retry
            )
        return self._messages

    @property
    def arcana(self) -> AsyncArcanaService:
        """Async ARCANA/RAG service (data plane + read-only control plane)."""
        if self._arcana is None:
            self._arcana = AsyncArcanaService(
                self._client, self._base_url, self._api_key, retry=self._retry
            )
        return self._arcana

    @property
    def models(self) -> AsyncModelsService:
        """Async model listing service."""
        if self._models is None:
            self._models = AsyncModelsService(self._client, self._base_url)
        return self._models

    async def get_rate_limits(self, *, model: str | None = None) -> RateLimitInfo:
        """Fetch current rate-limit status via a lightweight probe.

        The async twin of :meth:`SAIAClient.get_rate_limits
        <saia_python.SAIAClient.get_rate_limits>`: a ``POST /chat/completions``
        whose body holds only ``model`` returns 400 but carries the rate-limit
        headers, and counts as one request. ``model`` defaults to a served text
        model from ``GET /models``, looked up once per client. A 401/403 is
        surfaced as :class:`~saia_python.AuthenticationError`.
        """
        probe_model = model
        if probe_model is None:
            if self._probe_model is None:
                self._probe_model = probe_model_id(await self.models.list())
            probe_model = self._probe_model
        if probe_model is None:
            log.warning("get_rate_limits: GET /models listed no model to probe with")
            return RateLimitInfo()
        resp = await self._client.post(
            f"{self._base_url}/chat/completions",
            json={"model": probe_model},
            timeout=_CONTROL_PLANE_TIMEOUT,
        )
        if resp.status_code in (401, 403):
            raise_for_status(resp)
        info = parse_rate_limits(resp.headers)
        if info == RateLimitInfo():
            if model is None:
                # The picked model may have been retired: pick again next time.
                self._probe_model = None
            log.warning(
                "get_rate_limits: the probe (HTTP %s, model %r) carried no "
                "rate-limit headers",
                resp.status_code,
                probe_model,
            )
        return info

    async def arcana_version(self) -> str:
        """Return the ARCANA API version string."""
        return await self.arcana.version()

    async def arcana_heartbeat(self) -> bool:
        """Return ``True`` if the ARCANA backend is reachable (204)."""
        return await self.arcana.heartbeat()

    async def health_check(self, *, verbose: bool = False) -> bool | dict:
        """Verify the client can reach + authenticate against the API.

        The async twin of :meth:`SAIAClient.health_check
        <saia_python.SAIAClient.health_check>`: ``GET /models`` decides, and
        ``verbose=True`` returns the same diagnostic dict, ARCANA included.
        """
        model_count, error = 0, None
        try:
            model_count = len(await self.models.list_ids())
        except Exception as exc:
            error = f"models: {exc}"
        if not verbose:
            return error is None
        return health_report(
            self._base_url,
            model_count=model_count,
            error=error,
            arcana_error=await self.arcana._heartbeat_error(),
        )

    async def aclose(self) -> None:
        """Close the underlying ``httpx.AsyncClient`` (release the pool)."""
        await self._client.aclose()

    async def __aenter__(self) -> AsyncSAIAClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def __repr__(self) -> str:
        return f"AsyncSAIAClient(base_url={self._base_url!r})"
