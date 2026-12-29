"""``client.tokenizers``: the module's functions, bound to a client."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._catalogue import _DISPLAY_NORM_TO_REPO, GWDG_MODEL_REPOS, _norm, resolve_repo
from ._corpus import TokenDistribution, token_distribution
from ._counting import ChatTokenCount, chat_template_tokens
from ._download import (
    download_all_tokenizers,
    download_tokenizer,
    load_tokenizer,
    tokenizer_dir,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from transformers import PreTrainedTokenizerBase


def _repo_for_live_entry(entry: dict) -> str | None:
    """Best-effort repo for a live ``/models`` entry: by id, then by name."""
    mid = entry.get("id")
    if isinstance(mid, str):
        if mid in GWDG_MODEL_REPOS:
            return GWDG_MODEL_REPOS[mid]
        try:
            return resolve_repo(mid)
        except ValueError:
            pass
    name = entry.get("name")
    if isinstance(name, str):
        repo = _DISPLAY_NORM_TO_REPO.get(_norm(name))
        if repo:
            return repo
    return None


class TokenizerService:
    """Tokenizer access bound to a :class:`~saia_python.SAIAClient`.

    Reached as ``client.tokenizers``. Thin, stateful glue over the module-level
    functions that additionally knows the client's *live* model list, so it can
    annotate it with repositories and download the whole available set.

    Args:
        models_service: The client's :class:`~saia_python.models.ModelsService`,
            used to fetch the live model list.
        cache_dir: Default cache directory for this service's downloads
            (see :func:`tokenizer_dir`).
    """

    def __init__(
        self,
        models_service: Any | None = None,
        *,
        cache_dir: str | os.PathLike[str] | None = None,
    ):
        self._models = models_service
        self._cache_dir = cache_dir

    def available_repos(self, *, live: bool = True) -> dict[str, str | None]:
        """Map each available model id to its tokenizer repository.

        This is the answer to "does the models endpoint expose the repository?"
        — it does **not**: the live ``/models`` payload carries no repo field, so
        each live id is annotated here from the published catalogue
        (:data:`GWDG_MODEL_REPOS`). Ids with no known repository — notably the
        externally hosted proprietary models — map to ``None``.

        Args:
            live: Annotate the live ``/models`` listing. When ``False`` (or when
                no models service / the call fails), the static catalogue is
                returned instead.

        Returns:
            A mapping of model id → ``"org/name"`` repository (or ``None``).
        """
        if live and self._models is not None:
            try:
                entries = self._models.list()
            except Exception:  # noqa: BLE001 - fall back to the static catalogue
                entries = []
            if entries:
                return {
                    e.get("id"): _repo_for_live_entry(e) for e in entries if e.get("id")
                }
        return dict(GWDG_MODEL_REPOS)

    def download(self, model: str, **kwargs: Any) -> Path:
        """Download one model's tokenizer (see :func:`download_tokenizer`)."""
        kwargs.setdefault("cache_dir", self._cache_dir)
        return download_tokenizer(model, **kwargs)

    def download_all(
        self, *, open_only: bool = True, **kwargs: Any
    ) -> dict[str, Path | None]:
        """Download tokenizers for every available model.

        Wraps the live available-models listing and :func:`download_tokenizer`.
        With ``open_only=True`` (default) only the models with a known
        downloadable repository are attempted, so the proprietary external
        models are skipped rather than reported as failures.

        Args:
            open_only: Restrict to models with a known tokenizer repository.
            **kwargs: Forwarded to :func:`download_all_tokenizers`
                (``token``, ``force``, ``verbose``, ``cache_dir``).

        Returns:
            A mapping of model id → local directory (or ``None`` on failure).
        """
        kwargs.setdefault("cache_dir", self._cache_dir)
        repos = self.available_repos(live=True)
        models = (
            [mid for mid, repo in repos.items() if repo] if open_only else list(repos)
        )
        return download_all_tokenizers(models=models, **kwargs)

    def load(self, model: str, **kwargs: Any) -> PreTrainedTokenizerBase:
        """Load one model's tokenizer (see :func:`load_tokenizer`)."""
        kwargs.setdefault("cache_dir", self._cache_dir)
        return load_tokenizer(model, **kwargs)

    def chat_template_tokens(
        self,
        model: str | None = None,
        messages: list[dict[str, str]] | None = None,
        **kwargs: Any,
    ) -> ChatTokenCount:
        """Tokenize a conversation (see :func:`chat_template_tokens`)."""
        kwargs.setdefault("cache_dir", self._cache_dir)
        return chat_template_tokens(model, messages, **kwargs)

    def token_distribution(
        self,
        directory: str | os.PathLike[str],
        model: str | None = None,
        **kwargs: Any,
    ) -> TokenDistribution:
        """Tokenize a directory of files (see :func:`token_distribution`)."""
        kwargs.setdefault("cache_dir", self._cache_dir)
        return token_distribution(directory, model, **kwargs)

    def __repr__(self) -> str:
        return f"TokenizerService(cache_dir={tokenizer_dir(self._cache_dir)!r})"
