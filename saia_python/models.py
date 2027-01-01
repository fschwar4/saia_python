"""Models service — list available SAIA models."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

import requests

from ._http import DEFAULT_TIMEOUT, RetryPolicy, Timeout, coerce_retry, execute
from ._util import progress_iter
from .exceptions import raise_for_status

log = logging.getLogger(__name__)


#: The keys a listing entry may hold its model id under, in order of trust.
#: ``id`` is the OpenAI shape; the others cover gateways that name it differently.
_ID_KEYS = ("id", "modelId", "model_id", "model", "name", "model_name")


def model_id_of(entry: object) -> str | None:
    """Return the model id of one listing entry, or ``None`` if it names none.

    The one rule for "which key holds the id" (see :data:`_ID_KEYS`), for the
    sync and the async service and for :func:`probe_model_id`. An entry that is
    not a dict, or whose id is not a non-empty string, names no model.
    """
    if not isinstance(entry, dict):
        return None
    for key in _ID_KEYS:
        value = entry.get(key)
        if value:
            return value if isinstance(value, str) else None
    return None


def models_from_payload(payload: object) -> list[dict]:
    """Unwrap a ``GET /models`` payload into the list of model dicts.

    The rule behind :meth:`ModelsService.list` and its async twin: the
    ``{"data": [...]}`` envelope gives its ``data``, a bare list is returned as
    it is, and a single model dict (one that names an id) becomes a list of
    one. Anything else, such as an error object sent with HTTP 200, lists no
    models.
    """
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            return payload["data"]
        if "data" not in payload and model_id_of(payload) is not None:
            return [payload]
    return []


def model_ids_of(models: Iterable[object]) -> list[str]:
    """Return the model ids of a listing, de-duplicated in first-seen order.

    The rule behind :meth:`ModelsService.list_ids` and its async twin. Entries
    that name no model (see :func:`model_id_of`) are skipped.
    """
    seen: dict[str, None] = {}
    for entry in models:
        mid = model_id_of(entry)
        if mid is not None:
            seen.setdefault(mid, None)
    return list(seen)


#: Token budget of one tool-capability probe. Reasoning models think before they
#: call the tool: up to 153 tokens for this prompt (seen 2027-01-01).
_PROBE_MAX_TOKENS = 1000


def _read_probe(answer: object) -> tuple[bool, str | None]:
    """Read a tool-capability probe's answer: ``(calls a tool, problem)``.

    An answer cut off before a tool call says nothing about the model: it may
    still have been thinking. That is a problem, not a "no".
    """
    choices = answer.get("choices") if isinstance(answer, dict) else None
    choice = choices[0] if choices else {}
    if (choice.get("message") or {}).get("tool_calls"):
        return True, None
    if choice.get("finish_reason") == "length":
        return False, f"cut off at {_PROBE_MAX_TOKENS} tokens before a tool call"
    return False, None


def probe_model_id(models: list) -> str | None:
    """Pick a model id for a request that only needs *some* served model.

    Used by ``get_rate_limits()``: SAIA sends rate-limit headers only for a
    request that names a model it serves. Prefers a model whose ``status`` is
    ``ready`` and whose ``output`` includes text (when the listing says so),
    else the first id; ``None`` for an empty listing.

    Args:
        models: Model dicts as :meth:`ModelsService.list` returns them.
    """
    first = None
    for entry in models:
        mid = model_id_of(entry)
        if mid is None:
            continue
        if first is None:
            first = mid
        output = entry.get("output")
        text_out = not isinstance(output, list) or "text" in output
        if entry.get("status", "ready") == "ready" and text_out:
            return mid
    return first


class ModelsService:
    """Access the ``/models`` endpoint.

    Args:
        session: A :class:`requests.Session` with auth headers configured.
        base_url: The SAIA API base URL (e.g. ``https://chat-ai.academiccloud.de/v1``).
        timeout: Default ``(connect, read)`` timeout in seconds for the
            ``GET /models`` listing call, so it fails fast instead of hanging
            forever when the server accepts the request but never responds. A
            single ``float`` applies to both phases; pass ``None`` to disable.
            Defaults to ``(10, 60)``. (The tool-capability probe keeps its own
            per-request ``timeout``.)
        retry: The rate-limit :class:`~saia_python.RetryPolicy` of the
            tool-capability probe (``None`` gives the defaults, ``False``
            disables retry).
    """

    def __init__(
        self,
        session: requests.Session,
        base_url: str,
        *,
        timeout: Timeout = DEFAULT_TIMEOUT,
        retry: RetryPolicy | bool | None = None,
    ):
        self._session = session
        self._base_url = base_url
        self._timeout = timeout
        self._retry = coerce_retry(retry)

    def list_raw(self) -> dict:
        """Return the raw ``/models`` response envelope, as the API sent it.

        Unlike :meth:`list`, this does **not** unwrap the OpenAI-style
        ``{"object": "list", "data": [...]}`` envelope — it returns the
        parsed JSON verbatim. Use it when you need the full
        OpenAI-compatible payload, e.g. an adapter that re-serves SAIA's
        models at its own ``GET /v1/models`` endpoint::

            return client.models.list_raw()   # already the OpenAI envelope

        Returns:
            The parsed JSON response. For the SAIA / OpenAI-compatible API
            this is a dict of the form
            ``{"object": "list", "data": [...]}``.
        """
        resp = self._session.get(f"{self._base_url}/models", timeout=self._timeout)
        raise_for_status(resp)
        return resp.json()

    def list(self) -> list[dict]:
        """Return the full model list as returned by the API.

        Returns:
            A list of model dicts, each containing at least an ``"id"`` key.
        """
        return models_from_payload(self.list_raw())

    def list_ids(self) -> list[str]:
        """Return a deduplicated list of model ID strings."""
        return model_ids_of(self.list())

    def list_tool_capable(self, *, verbose: bool = False) -> list[str]:
        """Identify models that support tool calling by probing each one.

        Sends a minimal tool-calling request to each available model and
        checks whether the response contains a ``tool_calls`` field. This
        is a trial-and-error approach because the SAIA API does not expose
        tool support as model metadata.

        Args:
            verbose: If ``True``, print per-model results during probing.

        Returns:
            A list of model ID strings that responded with a tool call. A model
            that could not be probed (it is down, did not answer in time, or
            used up its tokens before it called the tool) is left out with a
            logged warning.

        Raises:
            RateLimitError: The rate limit is reached and the retry policy gave
                up. An empty or short list would read as "no tool support".
            AuthenticationError: The API key was rejected.

        Note:
            This method consumes API quota (one request per model) and may
            take several minutes depending on the number of available models.
        """
        model_ids = self.list_ids()

        _PROBE_TOOLS = [
            {
                "type": "function",
                "function": {
                    "name": "probe",
                    "description": "Test probe.",
                    "parameters": {
                        "type": "object",
                        "properties": {"x": {"type": "string"}},
                        "required": ["x"],
                    },
                },
            }
        ]
        _PROBE_MESSAGES = [
            {"role": "user", "content": "Call the probe tool with x='test'."}
        ]

        capable = []
        for mid in progress_iter(
            model_ids, desc="Probing models", unit="model", enabled=not verbose
        ):
            body: dict[str, Any] = {
                "model": mid,
                "messages": _PROBE_MESSAGES,
                "tools": _PROBE_TOOLS,
                "max_tokens": _PROBE_MAX_TOKENS,
            }
            problem = None
            has_tools = False
            try:
                resp = execute(
                    self._session,
                    "post",
                    f"{self._base_url}/chat/completions",
                    policy=self._retry,
                    idempotent=True,
                    json=body,
                    timeout=60,
                )
                if resp.status_code in (401, 429):
                    # True for every model, and no word about this one.
                    raise_for_status(resp)
                if resp.status_code == 403 or resp.status_code >= 500:
                    problem = f"HTTP {resp.status_code}"
                elif resp.status_code < 400:
                    has_tools, problem = _read_probe(resp.json())
                # Another 4xx is an answer: SAIA rejects tools for this model.
            except (requests.RequestException, ValueError) as exc:
                problem = f"{type(exc).__name__}: {exc}"
            if problem is not None:
                log.warning("list_tool_capable: could not probe %s (%s)", mid, problem)
            if has_tools:
                capable.append(mid)
            if verbose:
                status = "tool_calls" if has_tools else "no tools"
                print(f"  {mid:<45} {f'error: {problem}' if problem else status}")

        return capable

    def __repr__(self):
        return f"ModelsService(base_url={self._base_url!r})"
