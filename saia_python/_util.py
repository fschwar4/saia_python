"""Small internal utilities shared across services."""

from __future__ import annotations

import sys
import warnings
from collections.abc import Iterable, Iterator

#: Text of the warning every ARCANA entry point emits. Its beginning is
#: documented as the filter to silence it, so keep that part stable.
ARCANA_SWITCH_OFF = (
    "GWDG switches off the ARCANA API in the second quarter of 2027: every route "
    "under /arcanas/api/v1 and the 'arcana' field in /chat/completions. The "
    "successor is GWDG's saia-rag service; collections are not migrated "
    "automatically. See "
    "https://docs.ai.gwdg.de/en/user/ai-services/arcana/migration-guide/"
)


def warn_arcana_switch_off() -> None:
    """Emit the ARCANA switch-off :class:`FutureWarning` at the caller's line.

    The warning is attributed to the first frame outside this package. Python's
    default filter then shows it once per calling line, however deep inside the
    package it is raised.
    """
    package = __name__.partition(".")[0]
    level = 1
    frame = sys._getframe()
    while frame.f_back is not None and (
        frame.f_globals.get("__name__", "").partition(".")[0] == package
    ):
        frame = frame.f_back
        level += 1
    warnings.warn(ARCANA_SWITCH_OFF, FutureWarning, stacklevel=level)


def progress_iter(
    items: Iterable,
    *,
    desc: str,
    unit: str = "file",
    enabled: bool = True,
) -> Iterator:
    """Wrap ``items`` in a ``tqdm`` progress bar when available and ``enabled``.

    ``tqdm`` is an optional dependency, so this degrades to a plain iterator
    when it is not installed (or when ``enabled`` is ``False`` — e.g. a caller
    that prints its own per-item lines instead of a bar). Centralises the
    ``try: from tqdm.auto import tqdm`` dance that several services otherwise
    repeat.
    """
    if not enabled:
        return iter(items)
    try:
        from tqdm.auto import tqdm
    except ImportError:
        return iter(items)
    return tqdm(items, desc=desc, unit=unit)


def health_report(
    base_url: str,
    *,
    model_count: int,
    error: str | None,
    arcana_error: str | None,
) -> dict:
    """Build the ``health_check(verbose=True)`` dict, sync and async alike.

    Only ``error`` (from ``GET /models``) decides ``ok``. ARCANA is reported next
    to it: it can be down, or switched off, while everything else works.
    """
    if error is None:
        summary = f"OK: /models lists {model_count} models."
    else:
        summary = "Not OK: /models failed, see 'error'."
    if arcana_error is None:
        summary += " ARCANA answers."
    else:
        summary += f" ARCANA does not answer ({arcana_error})."
    return {
        "ok": error is None,
        "summary": summary,
        "base_url": base_url,
        "models_ok": error is None,
        "model_count": model_count,
        "error": error,
        "arcana_ok": arcana_error is None,
        "arcana_error": arcana_error,
    }
