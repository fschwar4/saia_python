"""Tokenizer support for the GWDG open-weight models.

The SAIA / Chat AI ``GET /models`` endpoint lists which models are available
but **does not** expose where each model's tokenizer lives — its per-model
payload carries ``id``, ``name``, ``input``/``output`` modalities, ``status``
and ``demand``, but no repository link. The mapping from a GWDG model id to its
upstream Hugging Face repository is only published, in human-readable form, in
the model catalogue at
https://docs.ai.gwdg.de/en/services/chat-ai/usage/models/index.html .

This module captures that mapping (:data:`GWDG_MODEL_REPOS`) and builds the
tooling on top of it:

- :func:`resolve_repo` — translate a GWDG model id (or display name, or a full
  ``org/name`` repo) into its Hugging Face repository.
- :func:`download_tokenizer` / :func:`download_all_tokenizers` — fetch only the
  *tokenizer* files (never the weights) into a local cache, defaulting to
  ``~/saia_python/tokenizers/`` and overridable per call or via the
  ``SAIA_TOKENIZER_DIR`` environment variable.
- :func:`load_tokenizer` — load a downloaded tokenizer through
  ``transformers.AutoTokenizer``.
- :func:`chat_template_tokens` — apply a model's chat template to a
  ``role``/``content`` conversation (the system prompt may be supplied inline or
  read from a ``.txt`` / ``.md`` file), and report the resulting token ids, the
  length, the *overhead* contributed by special / structural tokens versus the
  raw text, and the subword fertility. It is deliberately tolerant: a missing
  user turn (or any other gap a strict chat template would reject) degrades to a
  best-effort count with a recorded warning rather than raising.

The heavy third-party libraries (``transformers``, ``huggingface_hub``,
``tiktoken``) are an opt-in extra — install with ``pip install
saia-python[tokenizer]`` — and are imported lazily so that importing this module
(and the package as a whole) never requires them.

The code is split by task: ``_catalogue`` (models and repositories),
``_download`` (fetching and loading), ``_counting`` (one conversation or text),
``_corpus`` (a whole directory) and ``_service`` (``client.tokenizers``). Import
the names from here; the submodules are private.
"""

from ._catalogue import (
    GWDG_MODEL_REPOS,
    OPENAI_TIKTOKEN_ENCODINGS,
    available_open_models,
    repo_url,
    resolve_repo,
)
from ._corpus import (
    DEFAULT_IMAGE_EXTENSIONS,
    DEFAULT_TEXT_EXTENSIONS,
    FileTokenCount,
    TokenDistribution,
    token_distribution,
)
from ._counting import (
    ChatTokenCount,
    chat_template_length,
    chat_template_tokens,
    count_tiktoken_tokens,
    count_words,
    special_token_overhead,
    subword_fertility,
)
from ._download import (
    DEFAULT_TOKENIZER_DIR,
    GatedRepoAccessError,
    download_all_tokenizers,
    download_tokenizer,
    load_hf_token,
    load_tokenizer,
    tokenizer_dir,
)
from ._service import (
    TokenizerService,
)

__all__ = [
    "GWDG_MODEL_REPOS",
    "OPENAI_TIKTOKEN_ENCODINGS",
    "available_open_models",
    "repo_url",
    "resolve_repo",
    "DEFAULT_TOKENIZER_DIR",
    "GatedRepoAccessError",
    "download_all_tokenizers",
    "download_tokenizer",
    "load_hf_token",
    "load_tokenizer",
    "tokenizer_dir",
    "ChatTokenCount",
    "chat_template_length",
    "chat_template_tokens",
    "count_tiktoken_tokens",
    "count_words",
    "special_token_overhead",
    "subword_fertility",
    "DEFAULT_IMAGE_EXTENSIONS",
    "DEFAULT_TEXT_EXTENSIONS",
    "FileTokenCount",
    "TokenDistribution",
    "token_distribution",
    "TokenizerService",
]
