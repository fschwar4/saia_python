"""The GWDG model catalogue: which model has which Hugging Face repository."""

from __future__ import annotations

import re

# Single source of truth: ``(api_model_id, display_name, hf_repo)`` for every
# open-weight model GWDG hosts or has hosted. ``api_model_id`` is the string
# passed as ``"model"`` to the API (and returned as ``id`` by ``GET /models``);
# ``display_name`` is the catalogue's "Model" column (and the ``name`` field of
# the ``/models`` payload); ``hf_repo`` is the ``org/name`` the catalogue links
# to on https://huggingface.co . Sourced from the GWDG model catalogue and
# cross-checked against the live ``/models`` listing on 2026-06-21; the models
# added on 2026-10-09 come from the catalogue page alone. Of the four added on
# 2026-11-19, EuroLLM is on the catalogue page; deepseek-v4.1-flash-1017,
# glm-5.3 and mistral-large-4-1t-a52b were served by ``/models`` before the
# catalogue listed them, so their repos are the vendors' official repos whose
# names match the live ``name`` field (GWDG may serve a quantised variant; the
# tokenizer is the same). Their raw-text counts matched the ``prompt_tokens``
# of SAIA's ``/completions`` on 2026-11-19. Only open-weight
# models are listed — the externally hosted, proprietary models (GPT-5.x, o3,
# Claude, ...) have no downloadable tokenizer; see
# :data:`OPENAI_TIKTOKEN_ENCODINGS` for their byte-pair encodings.
_MODEL_TABLE: list[tuple[str, str, str]] = [
    # Served by GWDG as of 2026-11-19.
    # DeepSeek V4 ships no Jinja chat template (only a Python encoder), so
    # chat_template_tokens falls back to a plain render with a warning for it.
    (
        "deepseek-v4-flash-0731",
        "DeepSeek V4 Flash 0731",
        "deepseek-ai/DeepSeek-V4-Flash-0731",
    ),
    # Unlike V4, the V4.1 repo ships a chat_template.jinja.
    (
        "deepseek-v4.1-flash-1017",
        "DeepSeek V4.1 Flash 1017",
        "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    ),
    (
        "eurollm-22b-instruct-2512",
        "EuroLLM 22B Instruct 2512",
        "utter-project/EuroLLM-22B-Instruct-2512",
    ),
    ("gemma-4-31b-it", "Gemma 4 31B Instruct", "google/gemma-4-31B-it"),
    ("glm-5.3", "GLM 5.3", "zai-org/GLM-5.3"),
    # Its tokenizer_config names TokenizersBackend, a transformers 5 class.
    ("glm-5.3-flash", "GLM 5.3 Flash", "zai-org/GLM-5.3-Flash"),
    (
        "meta-llama-3.1-8b-instruct",
        "Llama 3.1 8B Instruct",
        "nvidia/Llama-3.1-8B-Instruct-FP8",
    ),
    (
        "mistral-large-4-1t-a52b",
        "Mistral Large 4 1T A52B",
        "mistralai/Mistral-Large-4-1T-A52B",
    ),
    (
        "qwen3-30b-a3b-instruct-2507",
        "Qwen 3 30B A3B Instruct 2507",
        "Qwen/Qwen3-30B-A3B-Instruct-2507-FP8",
    ),
    ("qwen3-coder-next", "Qwen 3 Coder Next", "Qwen/Qwen3-Coder-Next-FP8"),
    (
        "qwen3-omni-30b-a3b-instruct",
        "Qwen 3 Omni 30B A3B Instruct",
        "Qwen/Qwen3-Omni-30B-A3B-Instruct",
    ),
    ("qwen3.5-397b-a17b", "Qwen 3.5 397B A17B", "Qwen/Qwen3.5-397B-A17B-GPTQ-Int4"),
    ("qwen3.6-35b-a3b", "Qwen 3.6 35B A3B", "Qwen/Qwen3.6-35B-A3B-FP8"),
    ("qwen3.8-27b", "Qwen 3.8 27B", "Qwen/Qwen3.8-27B-FP8"),
    # Embedding models — served via /embeddings rather than the chat /models
    # listing, but their tokenizers are useful for sizing RAG chunks.
    # ``qwen3-embedding-4b`` is the model ARCANA's RAG pipeline uses internally.
    (
        "qwen3-embedding-4b",
        "Qwen3 Embedding 4B",
        "Qwen/Qwen3-Embedding-4B",
    ),
    (
        "e5-mistral-7b-instruct",
        "E5 Mistral 7B Instruct",
        "intfloat/e5-mistral-7b-instruct",
    ),
    # No longer served by GWDG (openai-gpt-oss-120b, devstral-2-123b-instruct-2512
    # and apertus-70b-instruct-2509 were retired on 2026-10-08). Kept because
    # their Hugging Face repos remain: the ids still resolve and the tokenizers
    # still download.
    (
        "apertus-70b-instruct-2509",
        "Apertus 70B Instruct 2509",
        "RedHatAI/Apertus-70B-Instruct-2509-FP8-dynamic",
    ),
    (
        "deepseek-r1-distill-llama-70b",
        "DeepSeek R1 Distill Llama 70B",
        "deepseek-ai/DeepSeek-R1-Distill-Llama-70B",
    ),
    (
        "devstral-2-123b-instruct-2512",
        "Devstral 2 123B Instruct 2512",
        "mistralai/Devstral-2-123B-Instruct-2512",
    ),
    ("glm-4.7", "GLM-4.7", "zai-org/GLM-4.7-FP8"),
    ("internvl3.5-30b-a3b", "InternVL 3.5 30B A3B", "OpenGVLab/InternVL3_5-30B-A3B-HF"),
    ("medgemma-27b-it", "MedGemma 27B Instruct", "google/medgemma-27b-it"),
    (
        "mistral-large-3-675b-instruct-2512",
        "Mistral Large 3 675B Instruct 2512",
        "mistralai/Mistral-Large-3-675B-Instruct-2512-NVFP4",
    ),
    ("openai-gpt-oss-120b", "GPT OSS 120B", "openai/gpt-oss-120b"),
    (
        "qwen3-coder-30b-a3b-instruct",
        "Qwen 3 Coder 30B A3B Instruct",
        "Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8",
    ),
    ("qwen3.5-122b-a10b", "Qwen 3.5 122B A10B", "Qwen/Qwen3.5-122B-A10B-GPTQ-Int4"),
    (
        "teuken-7b-instruct-research",
        "Teuken 7B Instruct Research",
        "openGPT-X/Teuken-7B-instruct-research-v0.4",
    ),
]

#: Mapping of GWDG API model id → Hugging Face ``org/name`` repository.
GWDG_MODEL_REPOS: dict[str, str] = {mid: repo for mid, _name, repo in _MODEL_TABLE}

# Normalised-display-name → repo, so the catalogue's "Model" column (which the
# ``/models`` payload echoes as ``name``) also resolves.
_DISPLAY_NORM_TO_REPO: dict[str, str] = {}

#: Best-effort ``tiktoken`` encoding for the externally hosted OpenAI models,
#: which have no downloadable tokenizer. Used by :func:`count_tiktoken_tokens`.
OPENAI_TIKTOKEN_ENCODINGS: dict[str, str] = {
    "gpt-4.1": "o200k_base",
    "gpt-4.1-mini": "o200k_base",
    "gpt-5": "o200k_base",
    "gpt-5-mini": "o200k_base",
    "gpt-5-nano": "o200k_base",
    "gpt-5.1": "o200k_base",
    "gpt-5.2": "o200k_base",
    "gpt-5.4": "o200k_base",
    "gpt-5.4-mini": "o200k_base",
    "gpt-5.4-nano": "o200k_base",
    "gpt-5.5": "o200k_base",
    "o3": "o200k_base",
    "o3-mini": "o200k_base",
}


def _norm(text: str) -> str:
    """Lower-case and strip everything but ``[a-z0-9]`` for fuzzy matching."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


for _mid, _name, _repo in _MODEL_TABLE:
    _DISPLAY_NORM_TO_REPO[_norm(_name)] = _repo
del _mid, _name, _repo


def available_open_models() -> list[str]:
    """Return the GWDG open-weight model ids known to this module.

    These are the keys of :data:`GWDG_MODEL_REPOS` — the models for which a
    tokenizer repository is published and can be downloaded, including the ones
    GWDG no longer serves. For the models available right now, annotate the live
    listing instead (:meth:`TokenizerService.available_repos`).
    """
    return list(GWDG_MODEL_REPOS)


def resolve_repo(model: str) -> str:
    """Translate a GWDG model into its Hugging Face ``org/name`` repository.

    Accepts, in order of preference:

    1. A GWDG API model id (e.g. ``"deepseek-v4-flash-0731"``) — exactly as
       returned by ``GET /models`` / passed as ``"model"`` in API calls.
    2. A full ``org/name`` Hugging Face repo (anything containing ``/``) — used
       verbatim, so callers can point at a model this module does not list yet.
    3. A catalogue display name (e.g. ``"DeepSeek V4 Flash 0731"``) or a loose
       spelling of an id — matched after normalisation (case / punctuation
       insensitive).

    Args:
        model: The model id, display name, or ``org/name`` repository.

    Returns:
        The Hugging Face repository as ``"org/name"``.

    Raises:
        ValueError: If ``model`` cannot be resolved to a known repository.
    """
    model = model.strip()
    # 2. Full org/name repo — pass through.
    if "/" in model:
        return model
    # 1. Exact API id.
    if model in GWDG_MODEL_REPOS:
        return GWDG_MODEL_REPOS[model]
    # 3. Normalised match against ids, display names, then repo basenames.
    norm = _norm(model)
    for mid, repo in GWDG_MODEL_REPOS.items():
        if _norm(mid) == norm:
            return repo
    if norm in _DISPLAY_NORM_TO_REPO:
        return _DISPLAY_NORM_TO_REPO[norm]
    for repo in GWDG_MODEL_REPOS.values():
        if _norm(repo.split("/")[-1]) == norm:
            return repo
    raise ValueError(
        f"Unknown GWDG model {model!r}. Pass a known model id "
        f"({', '.join(sorted(GWDG_MODEL_REPOS))}), a catalogue display name, or "
        f"a full 'org/name' Hugging Face repository."
    )


def repo_url(model: str) -> str:
    """Return the full ``https://huggingface.co/...`` URL for ``model``."""
    return f"https://huggingface.co/{resolve_repo(model)}"
