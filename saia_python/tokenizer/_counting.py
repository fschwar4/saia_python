"""Count the tokens of a conversation or a text."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ._catalogue import OPENAI_TIKTOKEN_ENCODINGS, resolve_repo
from ._download import _require, load_tokenizer

# ---------------------------------------------------------------------------
# Chat-template token counting
# ---------------------------------------------------------------------------

#: Catalogue repositories whose chat template differs from the one SAIA applies,
#: with what is known about the difference. Dated observations, not constants of
#: the API: docs/tokenizers.rst explains them and how to check them again.
_TEMPLATE_NOTES: dict[str, str] = {
    "nvidia/Llama-3.1-8B-Instruct-FP8": (
        "SAIA counts more prompt tokens for meta-llama-3.1-8b-instruct than this "
        "template: 20 more with a system message, 87 more without one (seen "
        "2026-11-23, SAIA's counts unchanged on 2026-12-29). See "
        "https://fschwar4.github.io/saia_python/tokenizers.html"
    ),
}


@dataclass
class ChatTokenCount:
    """The result of tokenizing a chat conversation against a model template.

    Attributes:
        model: The model the conversation was tokenized for (if known).
        repo: The resolved Hugging Face repository (if known).
        num_tokens: Length of the full chat-templated prompt, **including** the
            special and structural tokens the template inserts (BOS/EOS, role
            markers such as ``<|im_start|>``, the generation prompt, ...).
        num_text_tokens: Tokens contributed by the raw message *content* alone,
            encoded without any special tokens. The "pure text" baseline.
        overhead_tokens: ``num_tokens - num_text_tokens`` — how many tokens the
            chat template's special/structural scaffolding adds.
        overhead_ratio_text: ``overhead_tokens / num_text_tokens`` — the overhead
            relative to the raw text (e.g. ``0.5`` = the scaffolding adds half
            again as many tokens as the text itself). ``nan`` if no text tokens.
        overhead_ratio_total: ``overhead_tokens / num_tokens`` — the fraction of
            the full prompt that is special/structural overhead (always in
            ``[0, 1]`` for normal templates). ``nan`` if the prompt is empty.
        num_words: Whitespace-delimited word count across all message contents.
        fertility: Subword fertility of the raw text — ``num_text_tokens /
            num_words`` (tokens per word, special tokens excluded).
        fertility_with_special: ``num_tokens / num_words`` — fertility including
            the template's special/structural tokens.
        token_ids: The full templated token ids.
        tokens: The token *strings* for ``token_ids`` (empty if the tokenizer
            cannot map ids back to tokens).
        rendered: The chat template rendered to text (``None`` if rendering was
            not available).
        add_generation_prompt: Whether a trailing generation prompt is actually
            present in ``token_ids`` / ``rendered``. This is the *effective*
            value: it is forced to ``False`` if the requested generation prompt
            had to be dropped on a fallback path, so it never disagrees with the
            counted tokens.
        warnings: Non-fatal issues — e.g. the chat template rejected the
            conversation (missing user turn) and a fallback was used.
        notes: Known differences between this count and SAIA's own
            ``prompt_tokens``, for a catalogue template that is not the one
            SAIA applies (``meta-llama-3.1-8b-instruct``). Empty for a
            tokenizer you pass in yourself.
    """

    model: str | None
    repo: str | None
    num_tokens: int
    num_text_tokens: int
    overhead_tokens: int
    overhead_ratio_text: float
    overhead_ratio_total: float
    num_words: int
    fertility: float
    fertility_with_special: float
    token_ids: list[int]
    tokens: list[str]
    rendered: str | None
    add_generation_prompt: bool
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def summary(self, *, verbose: bool = False) -> str:
        """Return a one-line human-readable summary.

        Args:
            verbose: Add a line for each of :attr:`warnings` and :attr:`notes`.
        """
        line = (
            f"{self.num_tokens} tokens "
            f"({self.num_text_tokens} text + {self.overhead_tokens} overhead, "
            f"{self.overhead_ratio_total:.1%} of total), "
            f"{self.num_words} words, fertility {self.fertility:.3f}"
        )
        if not verbose:
            return line
        return "\n".join(
            [
                line,
                *(f"  warning: {text}" for text in self.warnings),
                *(f"  note: {text}" for text in self.notes),
            ]
        )


def count_words(text: str) -> int:
    """Count whitespace-delimited words — the denominator for fertility."""
    return len(text.split())


def _resolve_text(text: str | None, file: str | os.PathLike[str] | None) -> str | None:
    """Resolve a message body from an inline string or a text file.

    Exactly one source may be given. A ``file`` is read as UTF-8 and works for
    any plain-text format (``.txt``, ``.md``, ...).

    Raises:
        ValueError: If both ``text`` and ``file`` are provided.
        FileNotFoundError: If ``file`` is given but does not exist.
    """
    if file is not None:
        if text is not None:
            raise ValueError("Provide either the inline text or a file, not both.")
        path = Path(file).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"System prompt file not found: {path}")
        return path.read_text(encoding="utf-8")
    return text


def _build_messages(
    messages: list[dict[str, str]] | None,
    system: str | None,
    system_file: str | os.PathLike[str] | None,
    user: str | None,
    user_file: str | os.PathLike[str] | None,
    assistant: str | None,
) -> list[dict[str, str]]:
    """Assemble a role/content message list from the convenience arguments.

    An explicit ``messages`` list wins outright. Otherwise the system, user and
    assistant turns are assembled in that order, each optionally sourced from a
    file. Parts that are absent are simply skipped — a system-only or empty
    conversation is allowed here; tolerance for what the *template* makes of it
    is handled downstream.
    """
    if messages is not None:
        return [dict(m) for m in messages]
    built: list[dict[str, str]] = []
    sys_content = _resolve_text(system, system_file)
    if sys_content is not None:
        built.append({"role": "system", "content": sys_content})
    user_content = _resolve_text(user, user_file)
    if user_content is not None:
        built.append({"role": "user", "content": user_content})
    if assistant is not None:
        built.append({"role": "assistant", "content": assistant})
    return built


def _manual_render(messages: list[dict[str, str]]) -> str:
    """Fallback rendering when a chat template rejects the conversation."""
    return "\n".join(f"{m.get('role', '')}: {m.get('content') or ''}" for m in messages)


def _to_id_list(obj: Any) -> list[int]:
    """Normalise an ``apply_chat_template`` / ``encode`` result to ``list[int]``.

    Depending on the tokenizer (and ``transformers`` version),
    ``apply_chat_template(tokenize=True)`` may return a flat ``list[int]``, a
    ``BatchEncoding`` / dict (``{"input_ids": [...], ...}``), a tensor, or a
    batched ``[[...]]`` list. This flattens all of those to a single id list so
    the counts are never thrown off by the container shape.
    """
    from collections.abc import Mapping

    ids: Any = obj
    if isinstance(obj, Mapping):
        ids = obj.get("input_ids", obj)
    elif hasattr(obj, "input_ids"):
        ids = obj.input_ids
    if hasattr(ids, "tolist"):  # torch / numpy tensor
        ids = ids.tolist()
    # Unwrap a single batch dimension, e.g. [[1, 2, 3]] -> [1, 2, 3].
    if (
        isinstance(ids, (list, tuple))
        and len(ids) > 0
        and isinstance(ids[0], (list, tuple))
    ):
        ids = ids[0]
    return [int(x) for x in ids]


def _apply_template(
    tokenizer: Any,
    messages: list[dict[str, str]],
    add_generation_prompt: bool,
) -> tuple[list[int], str | None, bool, list[str]]:
    """Tokenize ``messages`` with the chat template, tolerating template gaps.

    Strict chat templates can reject otherwise-valid inputs (e.g. a missing user
    turn, or roles that do not alternate). Rather than propagate that as an
    error, this retries without the generation prompt and finally falls back to
    a manual render encoded with special tokens, recording what happened in the
    returned warnings list.

    Returns ``(token_ids, rendered, effective_add_generation_prompt, warnings)``.
    The rendered string and the effective flag always describe the *counted*
    ids: when the generation-prompt attempt is rejected and the retry drops it,
    both are re-derived without the generation prompt so the public fields never
    disagree with ``token_ids``.
    """
    warnings: list[str] = []
    if not messages:
        warnings.append("no messages supplied; counting an empty conversation")

    def _render(gen: bool) -> str | None:
        try:
            return tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=gen
            )
        except Exception:  # noqa: BLE001 - rendering is best-effort, for display
            return None

    try:
        ids = tokenizer.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=add_generation_prompt,
        )
        return (
            _to_id_list(ids),
            _render(add_generation_prompt),
            add_generation_prompt,
            warnings,
        )
    except Exception as exc:  # noqa: BLE001
        warnings.append(
            f"chat template rejected the conversation "
            f"({type(exc).__name__}: {exc}); retrying without a generation prompt"
        )

    try:
        ids = tokenizer.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=False,
        )
        # The generation prompt was dropped — re-render and report it as such
        # so rendered/flag stay consistent with the counted ids.
        return _to_id_list(ids), _render(False), False, warnings
    except Exception as exc:  # noqa: BLE001
        warnings.append(
            f"chat template still failed ({type(exc).__name__}: {exc}); "
            "falling back to a plain 'role: content' render with special tokens"
        )

    text = _manual_render(messages)
    ids = tokenizer.encode(text, add_special_tokens=True)
    return _to_id_list(ids), text, False, warnings


def chat_template_tokens(
    model: str | None = None,
    messages: list[dict[str, str]] | None = None,
    *,
    system: str | None = None,
    system_file: str | os.PathLike[str] | None = None,
    user: str | None = None,
    user_file: str | os.PathLike[str] | None = None,
    assistant: str | None = None,
    add_generation_prompt: bool = True,
    tokenizer: Any | None = None,
    cache_dir: str | os.PathLike[str] | None = None,
    repo: str | None = None,
    token: str | None = None,
) -> ChatTokenCount:
    """Apply a model's chat template to a conversation and measure it.

    Builds a ``role``/``content`` conversation — either from an explicit
    ``messages`` list or from the ``system`` / ``user`` / ``assistant``
    convenience arguments (the system prompt, and optionally the user turn, may
    be read from a ``.txt`` / ``.md`` file) — applies the model's chat template,
    and reports the full :class:`ChatTokenCount`: the templated length, the raw
    text length, the special/structural-token overhead between them, and the
    subword fertility.

    It is deliberately forgiving. A missing user turn, an empty conversation, or
    any other shape a strict template rejects is degraded to a best-effort count
    with an entry in :attr:`ChatTokenCount.warnings` — it never raises on
    account of a missing chat-template part.

    Either ``model`` (the tokenizer is loaded for you) or ``tokenizer`` (a
    pre-loaded ``transformers`` tokenizer, reused as-is) must be given.

    Args:
        model: A GWDG model id, display name, or ``org/name`` repo. Used to load
            the tokenizer when ``tokenizer`` is not supplied.
        messages: An explicit ``[{"role": ..., "content": ...}, ...]`` list. If
            given, the convenience arguments below are ignored.
        system: Inline system-prompt text.
        system_file: Path to a text file whose contents are the system prompt.
        user: Inline user-turn text.
        user_file: Path to a text file whose contents are the user turn.
        assistant: Inline assistant-turn text.
        add_generation_prompt: Append the template's generation prompt (the
            tokens that cue the model to start replying). Default ``True``.
        tokenizer: A pre-loaded tokenizer to use instead of loading one.
        cache_dir: Cache directory (see :func:`tokenizer_dir`).
        repo: Explicit Hugging Face repository, bypassing :func:`resolve_repo`.
        token: Hugging Face token for gated repos.

    Returns:
        A :class:`ChatTokenCount`.

    Raises:
        ValueError: If neither ``model`` nor ``tokenizer`` is provided, or if a
            message body is given both inline and as a file.
    """
    from_catalogue = tokenizer is None
    if tokenizer is None:
        if model is None:
            raise ValueError("Provide either a 'model' or a preloaded 'tokenizer'.")
        tokenizer = load_tokenizer(model, cache_dir=cache_dir, repo=repo, token=token)

    convo = _build_messages(messages, system, system_file, user, user_file, assistant)

    token_ids, rendered, effective_gen_prompt, warnings = _apply_template(
        tokenizer, convo, add_generation_prompt
    )

    # Raw-text baseline: encode each message body without special tokens.
    num_text_tokens = 0
    for m in convo:
        content = m.get("content", "")
        if content:
            num_text_tokens += len(tokenizer.encode(content, add_special_tokens=False))

    num_tokens = len(token_ids)
    overhead = num_tokens - num_text_tokens
    overhead_ratio_text = (
        overhead / num_text_tokens if num_text_tokens else float("nan")
    )
    overhead_ratio_total = overhead / num_tokens if num_tokens else float("nan")
    # An assistant message that only calls tools has ``"content": None``.
    num_words = sum(count_words(m.get("content") or "") for m in convo)

    fertility = num_text_tokens / num_words if num_words else float("nan")
    fertility_special = num_tokens / num_words if num_words else float("nan")

    tokens: list[str] = []
    convert = getattr(tokenizer, "convert_ids_to_tokens", None)
    if callable(convert):
        try:
            tokens = list(convert(token_ids))
        except Exception:  # noqa: BLE001 - token strings are a nicety, not core
            tokens = []

    resolved_repo = repo
    if resolved_repo is None and model is not None:
        try:
            resolved_repo = resolve_repo(model)
        except ValueError:
            resolved_repo = None

    note = _TEMPLATE_NOTES.get(resolved_repo or "") if from_catalogue else None

    return ChatTokenCount(
        model=model,
        repo=resolved_repo,
        num_tokens=num_tokens,
        num_text_tokens=num_text_tokens,
        overhead_tokens=overhead,
        overhead_ratio_text=overhead_ratio_text,
        overhead_ratio_total=overhead_ratio_total,
        num_words=num_words,
        fertility=fertility,
        fertility_with_special=fertility_special,
        token_ids=token_ids,
        tokens=tokens,
        rendered=rendered,
        add_generation_prompt=effective_gen_prompt,
        warnings=warnings,
        notes=[note] if note else [],
    )


def chat_template_length(
    model: str | None = None,
    messages: list[dict[str, str]] | None = None,
    **kwargs: Any,
) -> int:
    """Return only the templated token length (see :func:`chat_template_tokens`).

    A thin wrapper that discards everything but
    :attr:`ChatTokenCount.num_tokens`.
    """
    return chat_template_tokens(model, messages, **kwargs).num_tokens


def special_token_overhead(
    model: str | None = None,
    messages: list[dict[str, str]] | None = None,
    **kwargs: Any,
) -> int:
    """Return only the special/structural-token overhead.

    The number of tokens the chat template adds on top of the raw message text
    — see :attr:`ChatTokenCount.overhead_tokens`.
    """
    return chat_template_tokens(model, messages, **kwargs).overhead_tokens


def subword_fertility(
    model: str | None = None,
    messages: list[dict[str, str]] | None = None,
    *,
    include_special: bool = False,
    **kwargs: Any,
) -> float:
    """Return the subword fertility (tokens per word) of a conversation.

    Fertility is ``tokens / words``. The ``include_special`` flag selects the
    numerator:

    - ``include_special=False`` (default): the raw-text tokens only — the
      genuine subword fertility of the content
      (:attr:`ChatTokenCount.fertility`).
    - ``include_special=True``: the full chat-templated length, so the
      template's special/structural tokens are counted too
      (:attr:`ChatTokenCount.fertility_with_special`).

    Returns ``nan`` when the conversation contains no words.
    """
    result = chat_template_tokens(model, messages, **kwargs)
    return result.fertility_with_special if include_special else result.fertility


# ---------------------------------------------------------------------------
# tiktoken (externally hosted OpenAI models)
# ---------------------------------------------------------------------------


def count_tiktoken_tokens(
    text: str,
    *,
    model: str | None = None,
    encoding: str | None = None,
) -> int:
    """Count tokens with ``tiktoken`` — for the externally hosted OpenAI models.

    The proprietary models GWDG relays (GPT-5.x, o3, ...) have no downloadable
    Hugging Face tokenizer, but their byte-pair encoding is available through
    ``tiktoken``. This counts the tokens of a plain string under that encoding.

    Args:
        text: The text to tokenize.
        model: An OpenAI model id; its encoding is looked up in
            :data:`OPENAI_TIKTOKEN_ENCODINGS`, then via
            ``tiktoken.encoding_for_model``.
        encoding: An explicit ``tiktoken`` encoding name (e.g. ``"o200k_base"``)
            that overrides ``model``.

    When neither ``model`` nor ``encoding`` resolves to a known encoding
    (including the no-argument call), the count falls back to ``"o200k_base"``,
    the encoding shared by the current OpenAI models this module targets.

    Returns:
        The token count.

    Raises:
        ImportError: If the ``[tokenizer]`` extra is not installed.
    """
    tiktoken = _require("tiktoken")
    if encoding is None and model is not None:
        encoding = OPENAI_TIKTOKEN_ENCODINGS.get(model)
        if encoding is None:
            try:
                enc = tiktoken.encoding_for_model(model)
                return len(enc.encode(text))
            except Exception:  # noqa: BLE001 - fall back to a modern default
                encoding = "o200k_base"
    enc = tiktoken.get_encoding(encoding or "o200k_base")
    return len(enc.encode(text))
