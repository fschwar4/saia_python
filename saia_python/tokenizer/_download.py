"""Download the tokenizers and load them: Hugging Face access, cache, files."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._catalogue import available_open_models, resolve_repo

if TYPE_CHECKING:  # pragma: no cover - typing only
    from transformers import PreTrainedTokenizerBase

# The tokenizer-only files we pull from a repo. Deliberately excludes the model
# weights (``*.safetensors`` / ``*.bin``) so a download is a few MB, not GBs.
_TOKENIZER_FILE_PATTERNS: list[str] = [
    "tokenizer.json",
    "tokenizer_config.json",
    "tokenizer.model",
    "tokenizer.model.v3",
    "special_tokens_map.json",
    "added_tokens.json",
    "vocab.json",
    "vocab.txt",
    "merges.txt",
    "spiece.model",
    "chat_template.jinja",
    "chat_template.json",
    "generation_config.json",
    "config.json",
    "preprocessor_config.json",
    "*.tiktoken",
]

#: Default directory for downloaded tokenizers (``~/saia_python/tokenizers/``).
DEFAULT_TOKENIZER_DIR: Path = Path.home() / "saia_python" / "tokenizers"
_ENV_DIR_VAR = "SAIA_TOKENIZER_DIR"

# Written into a repo's local dir once a download finishes, so an interrupted
# download is never mistaken for a complete one (see ``download_tokenizer``).
_COMPLETE_MARKER = ".saia_tokenizer_complete"

# Process-wide cache so repeated ``load_tokenizer`` calls don't re-parse files.
_LOADED: dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Lazy imports for the optional [tokenizer] extra
# ---------------------------------------------------------------------------


def _require(module: str):
    """Import an optional ``[tokenizer]`` dependency or raise a helpful error."""
    import importlib

    try:
        return importlib.import_module(module)
    except ImportError as exc:  # pragma: no cover - exercised via integration
        raise ImportError(
            f"Tokenizer support requires the optional {module!r} dependency. "
            "Install the extra with:\n    pip install saia-python[tokenizer]"
        ) from exc


# ---------------------------------------------------------------------------
# Hugging Face token discovery
# ---------------------------------------------------------------------------

# Environment / dotenv keys searched for a Hugging Face access token, in order.
_HF_TOKEN_VARS = ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN")
# Dotenv-style files searched (in the cwd, then the home directory).
_HF_TOKEN_FILES = (".env", ".saia_env")


def load_hf_token(path: str | os.PathLike[str] | None = None) -> str | None:
    """Discover a Hugging Face access token for authenticated downloads.

    An HF token raises the Hub's anonymous rate limits and is required for gated
    or private repositories. Resolution order:

    1. ``path`` — an explicit ``.env``-style file (any of the ``HF_TOKEN`` /
       ``HUGGING_FACE_HUB_TOKEN`` / ``HUGGINGFACE_TOKEN`` keys).
    2. Those same environment variables.
    3. A ``.env`` then ``.saia_env`` file in the current working directory, then
       in the home directory.

    Returns ``None`` when no token is configured — public repositories still
    download anonymously (just rate-limited), so a missing token is not an error.

    Note:
        This is independent of ``huggingface_hub``'s own discovery (its cached
        ``huggingface-cli login`` token / ``HF_TOKEN`` env). When this returns
        ``None``, the Hub library's own discovery still applies.
    """
    from ..auth import _parse_dotenv

    if path is not None:
        values = _parse_dotenv(Path(path).expanduser())
        for var in _HF_TOKEN_VARS:
            if values.get(var):
                return values[var]
        return None

    for var in _HF_TOKEN_VARS:
        value = os.environ.get(var)
        if value and value.strip():
            return value.strip()

    for directory in (Path.cwd(), Path.home()):
        for filename in _HF_TOKEN_FILES:
            candidate = directory / filename
            if candidate.exists():
                values = _parse_dotenv(candidate)
                for var in _HF_TOKEN_VARS:
                    if values.get(var):
                        return values[var]
    return None


# ---------------------------------------------------------------------------
# Gated-repository errors
# ---------------------------------------------------------------------------


class GatedRepoAccessError(RuntimeError):
    """A tokenizer download was blocked because the repository is *gated*.

    The repository exists and its tokenizer files are present, but Hugging Face
    denied access (HTTP 403): a gated repo requires accepting its licence on the
    model page **and** an ``HF_TOKEN`` for the accepting account. A few catalogue
    entries are gated — e.g. ``google/medgemma-27b-it`` (Google's Health AI
    terms). The original ``huggingface_hub`` error is preserved as the exception
    cause (``__cause__``).
    """


_GATED_TEXT = re.compile(r"\bgated\b|\b40[13] Client Error\b", re.IGNORECASE)


def _looks_gated(exc: Exception) -> bool:
    """Heuristic: does ``exc`` look like a gated / unauthorized Hub error?

    Goes by the exception's name (``GatedRepoError``), the HTTP status of its
    response and the Hub's wording. A bare 401 or 403 somewhere in the message
    says nothing: it may be part of a path or a request id.
    """
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return (
        "gated" in type(exc).__name__.lower()
        or status in (401, 403)
        or _GATED_TEXT.search(str(exc)) is not None
    )


def _gated_repo_message(model: str, repo: str) -> str:
    """Build the expressive, actionable message for a gated-repo denial."""
    url = f"https://huggingface.co/{repo}"
    return (
        f"Access to the gated Hugging Face repository '{repo}' (GWDG model "
        f"'{model}') was denied (HTTP 403). The tokenizer exists, but the repo "
        f"is licence-gated. To download it:\n"
        f"  1. Open {url} and accept the licence (sign in first).\n"
        f"  2. Create a read token at https://huggingface.co/settings/tokens.\n"
        f"  3. Provide it as HF_TOKEN — in the environment or a .env / .saia_env "
        f"file (see saia_python.tokenizer.load_hf_token) — then retry.\n"
        f"In a download_all_tokenizers() run this model is recorded as None and "
        f"the batch continues."
    )


# ---------------------------------------------------------------------------
# Download cache management
# ---------------------------------------------------------------------------


def tokenizer_dir(cache_dir: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the directory tokenizers are cached in.

    Resolution order: the explicit ``cache_dir`` argument, then the
    ``SAIA_TOKENIZER_DIR`` environment variable, then
    :data:`DEFAULT_TOKENIZER_DIR` (``~/saia_python/tokenizers/``). ``~`` is
    expanded in all cases.
    """
    if cache_dir is not None:
        return Path(cache_dir).expanduser()
    env = os.environ.get(_ENV_DIR_VAR)
    if env and env.strip():
        return Path(env).expanduser()
    return DEFAULT_TOKENIZER_DIR


def _local_repo_dir(repo: str, cache_dir: str | os.PathLike[str] | None) -> Path:
    """Return the local directory a given ``org/name`` repo maps to."""
    return tokenizer_dir(cache_dir) / repo


def download_tokenizer(
    model: str,
    *,
    cache_dir: str | os.PathLike[str] | None = None,
    repo: str | None = None,
    token: str | None = None,
    force: bool = False,
) -> Path:
    """Download a model's tokenizer files into the local cache.

    Only the tokenizer-relevant files are fetched (see
    :data:`_TOKENIZER_FILE_PATTERNS`); the model weights are never downloaded,
    so this stays in the low-megabytes range. Files land in
    ``<cache_dir>/<org>/<name>/``.

    Args:
        model: A GWDG model id, display name, or ``org/name`` repo
            (see :func:`resolve_repo`).
        cache_dir: Where to store the files. Defaults to
            :func:`tokenizer_dir` (``~/saia_python/tokenizers/``).
        repo: Explicit Hugging Face repository, bypassing :func:`resolve_repo`.
        token: A Hugging Face access token, for gated/private repos and to lift
            the anonymous rate limit. When omitted, it is resolved via
            :func:`load_hf_token` (``HF_TOKEN`` env, then ``.env`` / ``.saia_env``);
            if that finds nothing, ``huggingface_hub``'s own discovery (cached
            login) still applies.
        force: Re-download even if the files already exist locally.

    Returns:
        The local directory containing the tokenizer files.

    Raises:
        ImportError: If the ``[tokenizer]`` extra is not installed.
    """
    repo = repo or resolve_repo(model)
    target = _local_repo_dir(repo, cache_dir)
    # Short-circuit only on a completion marker written *after* a successful
    # download — never on a single file. An interrupted download leaves the
    # marker absent, so the next call re-runs (resumable) snapshot_download
    # instead of handing a half-populated directory to ``from_pretrained``.
    if not force and (target / _COMPLETE_MARKER).exists():
        return target

    if token is None:
        token = load_hf_token()
    hub = _require("huggingface_hub")
    target.mkdir(parents=True, exist_ok=True)
    # With force=True an earlier marker may exist; it must not vouch for files
    # that this download replaces only in part.
    (target / _COMPLETE_MARKER).unlink(missing_ok=True)
    try:
        hub.snapshot_download(
            repo_id=repo,
            allow_patterns=_TOKENIZER_FILE_PATTERNS,
            local_dir=str(target),
            token=token,
        )
    except Exception as exc:  # noqa: BLE001 - re-raised, gated case made expressive
        if _looks_gated(exc):
            raise GatedRepoAccessError(_gated_repo_message(model, repo)) from exc
        raise
    (target / _COMPLETE_MARKER).write_text("ok", encoding="utf-8")
    return target


def download_all_tokenizers(
    *,
    models: list[str] | None = None,
    cache_dir: str | os.PathLike[str] | None = None,
    token: str | None = None,
    force: bool = False,
    verbose: bool = False,
) -> dict[str, Path | None]:
    """Download the tokenizers for many models, tolerating per-model failures.

    Convenience wrapper that loops :func:`download_tokenizer` over a model list.
    With ``models=None`` it covers every open-weight model in
    :data:`GWDG_MODEL_REPOS`. A model that fails (e.g. a gated repo without a
    token, or a transient network error) is recorded as ``None`` instead of
    aborting the whole batch.

    To drive this from the *live* set of available models, fetch the ids first::

        from saia_python import SAIAClient, download_all_tokenizers
        ids = SAIAClient().models.list_ids()
        download_all_tokenizers(models=ids)

    Args:
        models: Model ids/names to download. Defaults to all open-weight models.
        cache_dir: Cache directory (see :func:`tokenizer_dir`).
        token: Hugging Face token. Resolved once via :func:`load_hf_token` when
            omitted (``HF_TOKEN`` env, then ``.env`` / ``.saia_env``).
        force: Re-download even if cached.
        verbose: Print a per-model success/failure line.

    Returns:
        A mapping of input model id → local directory (or ``None`` on failure).

    Raises:
        ImportError: If the ``[tokenizer]`` extra is not installed; no model
            could be downloaded then.
    """
    from .._util import progress_iter

    if token is None:
        token = load_hf_token()
    targets = models if models is not None else available_open_models()
    results: dict[str, Path | None] = {}
    for model in progress_iter(
        targets, desc="Downloading tokenizers", unit="model", enabled=not verbose
    ):
        try:
            path = download_tokenizer(
                model, cache_dir=cache_dir, token=token, force=force
            )
            results[model] = path
            if verbose:
                print(f"  {model:<40} -> {path}")
        except ImportError:
            raise  # the missing extra, not a problem of this model
        except Exception as exc:  # noqa: BLE001 - report and continue
            results[model] = None
            if verbose:
                print(f"  {model:<40} FAILED: {_describe_download_error(model, exc)}")
    return results


def _describe_download_error(model: str, exc: Exception) -> str:
    """A one-line failure reason, with a licence hint for gated repos."""
    name = type(exc).__name__
    if _looks_gated(exc):
        try:
            where = f"https://huggingface.co/{resolve_repo(model)}"
        except ValueError:
            where = model
        return (
            f"{name}: gated repository — accept the licence at {where} "
            "(signed in as your HF_TOKEN account), then retry"
        )
    reason = next((line for line in str(exc).splitlines() if line.strip()), "")
    return f"{name}: {reason[:200]}" if reason else name


# ---------------------------------------------------------------------------
# Tokenizer loading
# ---------------------------------------------------------------------------


def load_tokenizer(
    model: str,
    *,
    cache_dir: str | os.PathLike[str] | None = None,
    repo: str | None = None,
    token: str | None = None,
    download: bool = True,
    trust_remote_code: bool = False,
    **from_pretrained_kwargs: Any,
) -> PreTrainedTokenizerBase:
    """Load a model's tokenizer via ``transformers.AutoTokenizer``.

    The tokenizer files are taken from the local cache, downloading them first
    when missing (unless ``download=False``). Loaded tokenizers are cached per
    process, so repeated calls for the same model are cheap.

    Args:
        model: A GWDG model id, display name, or ``org/name`` repo.
        cache_dir: Cache directory (see :func:`tokenizer_dir`).
        repo: Explicit Hugging Face repository, bypassing :func:`resolve_repo`.
        token: Hugging Face token for gated repos.
        download: Download the files if they are not already cached. When
            ``False`` and the cache is empty, loading raises.
        trust_remote_code: Forwarded to ``AutoTokenizer.from_pretrained`` — a
            few tokenizers ship a custom class and need this.
        **from_pretrained_kwargs: Extra keyword arguments forwarded verbatim to
            ``AutoTokenizer.from_pretrained``.

    Returns:
        A ``transformers.PreTrainedTokenizerBase`` instance.

    Raises:
        ImportError: If the ``[tokenizer]`` extra is not installed.
    """
    repo = repo or resolve_repo(model)
    # Key the process cache on everything that changes the returned tokenizer —
    # including the forwarded ``from_pretrained`` options (``use_fast``,
    # ``revision``, ``padding_side``, ...) — so distinct load options don't
    # collapse onto one cached instance. (``token`` is excluded: it gates
    # access but does not alter the tokenizer.)
    opts_key = repr(sorted(from_pretrained_kwargs.items()))
    cache_key = f"{tokenizer_dir(cache_dir)}::{repo}::{trust_remote_code}::{opts_key}"
    cached = _LOADED.get(cache_key)
    if cached is not None:
        return cached

    if token is None:
        token = load_hf_token()
    if download:
        local = download_tokenizer(model, cache_dir=cache_dir, repo=repo, token=token)
    else:
        local = _local_repo_dir(repo, cache_dir)

    transformers = _require("transformers")
    tok = transformers.AutoTokenizer.from_pretrained(
        str(local),
        token=token,
        trust_remote_code=trust_remote_code,
        **from_pretrained_kwargs,
    )
    _LOADED[cache_key] = tok
    return tok
