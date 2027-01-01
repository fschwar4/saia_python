"""SAIA Python — a wrapper for the GWDG SAIA platform REST API.

Provides both an object-oriented and a functional interface::

    # OOP
    from saia_python import SAIAClient
    client = SAIAClient(api_key="...")
    client.models.list_ids()

    # Functional
    from saia_python import list_model_ids, chat_completion
    list_model_ids()
"""

from __future__ import annotations

import concurrent.futures
from importlib.metadata import PackageNotFoundError, version

from ._http import RetryPolicy
from ._payloads import (
    INFERENCE_SERVICE,
    apply_arcana_fields,
    arcana_chat_headers,
    build_chat_body,
    build_completion_body,
    build_message_body,
    build_response_body,
)
from ._streaming import SSEStream
from .arcana_references import (
    ArcanaReference,
    ParsedReferences,
    ReferencesSplitter,
    is_arcana_event,
    parse_arcana_references,
    parse_reference_entries,
    split_compound_anchors,
)
from .auth import (
    DEFAULT_BASE_URL,
    add_arcana_to_config,
    load_api_key,
    load_arcana_ids,
    load_config,
    load_username,
    remove_arcana_from_config,
    resolve_base_url,
)
from .client import SAIAClient
from .documents import ConversionImage, ConversionResult
from .exceptions import (
    APIError,
    AuthenticationError,
    RateLimitError,
    SAIAError,
    StructuredOutputError,
)
from .openai_compat import create_openai_client
from .rate_limits import RateLimitInfo, format_rate_limit_error, parse_rate_limits
from .responses import (
    AsyncTextIterator,
    TextIterator,
    aiter_text,
    iter_text,
    reasoning_of,
    text_of,
    usage_of,
)
from .structured import parse_structured, response_format_for
from .tokenizer import (
    DEFAULT_TOKENIZER_DIR,
    GWDG_MODEL_REPOS,
    OPENAI_TIKTOKEN_ENCODINGS,
    ChatTokenCount,
    FileTokenCount,
    GatedRepoAccessError,
    TokenDistribution,
    TokenizerService,
    available_open_models,
    chat_template_length,
    chat_template_tokens,
    count_tiktoken_tokens,
    download_all_tokenizers,
    download_tokenizer,
    load_hf_token,
    load_tokenizer,
    repo_url,
    resolve_repo,
    special_token_overhead,
    subword_fertility,
    token_distribution,
)

try:
    __version__ = version("saia-python")
except PackageNotFoundError:
    __version__ = "0.0.0-dev"

__all__ = [
    # Meta
    "__version__",
    # Client
    "SAIAClient",
    "resolve_base_url",
    "DEFAULT_BASE_URL",
    "create_openai_client",
    "RetryPolicy",
    # Auth
    "load_api_key",
    "load_arcana_ids",
    "load_config",
    "load_username",
    "add_arcana_to_config",
    "remove_arcana_from_config",
    # Exceptions
    "SAIAError",
    "AuthenticationError",
    "RateLimitError",
    "APIError",
    "StructuredOutputError",
    # Rate limits
    "RateLimitInfo",
    "parse_rate_limits",
    "format_rate_limit_error",
    # Request builders (pure — shared by sync, async, and external gateways)
    "build_chat_body",
    "build_completion_body",
    "build_response_body",
    "build_message_body",
    "apply_arcana_fields",
    "arcana_chat_headers",
    "INFERENCE_SERVICE",
    # Response helpers
    "text_of",
    "reasoning_of",
    "iter_text",
    "aiter_text",
    "TextIterator",
    "AsyncTextIterator",
    "usage_of",
    "SSEStream",
    # Structured output (Pydantic v2 models)
    "response_format_for",
    "parse_structured",
    # ARCANA reference parsing
    "ArcanaReference",
    "ParsedReferences",
    "ReferencesSplitter",
    "parse_arcana_references",
    "parse_reference_entries",
    "split_compound_anchors",
    "is_arcana_event",
    # Tokenizers ([tokenizer] extra)
    "GWDG_MODEL_REPOS",
    "OPENAI_TIKTOKEN_ENCODINGS",
    "DEFAULT_TOKENIZER_DIR",
    "ChatTokenCount",
    "FileTokenCount",
    "TokenDistribution",
    "TokenizerService",
    "GatedRepoAccessError",
    "available_open_models",
    "resolve_repo",
    "repo_url",
    "load_hf_token",
    "download_tokenizer",
    "download_all_tokenizers",
    "load_tokenizer",
    "chat_template_tokens",
    "chat_template_length",
    "special_token_overhead",
    "subword_fertility",
    "count_tiktoken_tokens",
    "token_distribution",
    # Functional API
    "list_models",
    "list_model_ids",
    "chat_completion",
    "transcribe",
    "translate",
    "list_arcanas",
    "get_arcana",
    "upload_to_arcana",
    "arcana_chat",
    "get_rate_limits",
    "convert_document",
    "ConversionResult",
    "ConversionImage",
]

# Async API (the ``[async]`` extra: ``pip install saia-python[async]``). Exposed
# lazily so importing ``saia_python`` never pulls ``httpx`` for sync-only users;
# ``from saia_python import AsyncSAIAClient`` still works when httpx is present.
# Kept OUT of ``__all__`` so ``from saia_python import *`` stays httpx-free.
_ASYNC_EXPORTS = frozenset(
    {
        "AsyncSAIAClient",
        "AsyncChatService",
        "AsyncChatCompletions",
        "AsyncCompletionsService",
        "AsyncResponsesService",
        "AsyncMessagesService",
        "AsyncArcanaService",
        "AsyncModelsService",
    }
)


def __getattr__(name: str):
    """Lazily resolve the async client from :mod:`saia_python.aio` on access."""
    if name in _ASYNC_EXPORTS:
        from . import aio

        return getattr(aio, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _make_client(api_key: str | None = None, base_url: str | None = None) -> SAIAClient:
    kwargs: dict = {}
    if api_key is not None:
        kwargs["api_key"] = api_key
    if base_url is not None:
        kwargs["base_url"] = base_url
    return SAIAClient(**kwargs)


# --- Models ---


def list_models(
    *, api_key: str | None = None, base_url: str | None = None
) -> list[dict]:
    """List all available models (functional API)."""
    return _make_client(api_key, base_url).models.list()


def list_model_ids(
    *, api_key: str | None = None, base_url: str | None = None
) -> list[str]:
    """List model ID strings (functional API)."""
    return _make_client(api_key, base_url).models.list_ids()


# --- Chat ---


def chat_completion(
    model: str,
    messages: list[dict],
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> dict | SSEStream:
    """Send a chat completion request (functional API).

    See :meth:`ChatCompletions.create <saia_python.chat.ChatCompletions.create>`
    for full parameter docs. With ``stream=True`` this returns an iterable
    ``SSEStream`` instead of a dict.
    """
    return _make_client(api_key, base_url).chat.completions.create(
        model=model, messages=messages, **kwargs
    )


# --- Voice ---


def transcribe(
    file_path: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> str | concurrent.futures.Future[str]:
    """Transcribe an audio file (functional API).

    See :meth:`VoiceService.transcribe` for full parameter docs. Passing
    ``wait=False`` returns a :class:`concurrent.futures.Future` instead of
    the transcription string.
    """
    return _make_client(api_key, base_url).voice.transcribe(file_path, **kwargs)


def translate(
    file_path: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> str | concurrent.futures.Future[str]:
    """Translate an audio file to English (functional API).

    See :meth:`VoiceService.translate` for full parameter docs. Passing
    ``wait=False`` returns a :class:`concurrent.futures.Future` instead of
    the translation string.
    """
    return _make_client(api_key, base_url).voice.translate(file_path, **kwargs)


# --- ARCANA ---


def list_arcanas(
    *, api_key: str | None = None, base_url: str | None = None
) -> list[dict]:
    """List all arcanas (functional API)."""
    return _make_client(api_key, base_url).arcana.list()


def get_arcana(
    name: str, *, api_key: str | None = None, base_url: str | None = None
) -> dict:
    """Get a specific arcana by name (functional API)."""
    return _make_client(api_key, base_url).arcana.get(name)


def upload_to_arcana(
    name: str,
    file_path: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> dict | None:
    """Upload a file to an arcana (functional API).

    ``overwrite`` and ``timeout`` are passed on to
    :meth:`~saia_python.arcana.ArcanaService.upload`.
    """
    return _make_client(api_key, base_url).arcana.upload(name, file_path, **kwargs)


def arcana_chat(
    model: str,
    messages: list[dict],
    arcana_id: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> dict | SSEStream:
    """Chat with RAG context from an arcana (functional API).

    With ``stream=True`` this returns an iterable ``SSEStream`` instead of a dict.
    """
    return _make_client(api_key, base_url).arcana.chat(
        model=model, messages=messages, arcana_id=arcana_id, **kwargs
    )


# --- Rate Limits ---


def get_rate_limits(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
) -> RateLimitInfo:
    """Fetch current rate-limit status (functional API).

    See :meth:`SAIAClient.get_rate_limits`: one probe request, which names
    ``model`` or a served text model looked up from ``GET /models``.
    """
    return _make_client(api_key, base_url).get_rate_limits(model=model)


# --- Documents ---


def convert_document(
    file_path: str,
    *,
    response_type: str = "markdown",
    api_key: str | None = None,
    base_url: str | None = None,
    **kwargs,
) -> ConversionResult:
    """Convert a document using the Docling service (functional API).

    See :meth:`DocumentService.convert` for full parameter docs.
    """
    return _make_client(api_key, base_url).documents.convert(
        file_path, response_type=response_type, **kwargs
    )
