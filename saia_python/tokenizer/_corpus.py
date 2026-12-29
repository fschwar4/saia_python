"""Token statistics for the files of a directory, e.g. a RAG corpus."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._catalogue import resolve_repo
from ._counting import count_words
from ._download import load_tokenizer

#: Extensions treated as UTF-8 text and tokenized as content (RAG chunks, docs).
DEFAULT_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".markdown",
        ".mdx",
        ".txt",
        ".text",
        ".rst",
        ".org",
        ".json",
        ".jsonl",
        ".ndjson",
        ".csv",
        ".tsv",
        ".yaml",
        ".yml",
        ".toml",
        ".html",
        ".htm",
        ".xml",
        ".tex",
        ".srt",
        ".vtt",
        ".log",
        ".py",
        ".js",
        ".ts",
        ".java",
        ".c",
        ".cpp",
        ".go",
        ".rs",
        ".sh",
    }
)
#: Extensions treated as images (token cost estimated from pixel dimensions).
DEFAULT_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff", ".tif"}
)


def _percentile(sorted_vals: list[int], p: float) -> float:
    """Linear-interpolation percentile of an already-sorted list."""
    if not sorted_vals:
        return float("nan")
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * (p / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return float(sorted_vals[int(k)])
    return sorted_vals[lo] * (hi - k) + sorted_vals[hi] * (k - lo)


def _estimate_image_tokens(path: Path, patch_size: int) -> int | None:
    """Estimate how many tokens an image is worth, from its pixel grid.

    Coarse, model-agnostic heuristic: the number of ``patch_size``×``patch_size``
    patches covering the image (``ceil(w/p) * ceil(h/p)``). The exact count for a
    given vision model depends on its processor (pixel budget, patch merging),
    so treat this as a comparable estimate across a corpus, not an exact count.
    Returns ``None`` if Pillow is unavailable or the image cannot be read.
    """
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as im:
            width, height = im.size
    except Exception:  # noqa: BLE001 - unreadable/corrupt image -> uncounted
        return None
    patches = math.ceil(width / patch_size) * math.ceil(height / patch_size)
    return max(1, patches)


@dataclass
class FileTokenCount:
    """Token count for one file in a :func:`token_distribution` scan.

    Attributes:
        path: Path relative to the scanned root (POSIX separators).
        kind: ``"text"``, ``"image"``, or ``"skipped"``.
        num_tokens: Token count — text tokens for text files, an *estimate* for
            images (see :func:`_estimate_image_tokens`), ``0`` when skipped. An
            image that cannot be estimated is skipped too.
        num_words: Whitespace word count (``0`` for images / skipped).
        size_bytes: File size on disk.
        note: Why a file was skipped or how its count was derived (e.g.
            ``"image estimate"``), else ``None``.
    """

    path: str
    kind: str
    num_tokens: int
    num_words: int
    size_bytes: int
    note: str | None = None


@dataclass
class TokenDistribution:
    """Token statistics over a directory of files (e.g. a RAG corpus).

    Returned by :func:`token_distribution`. The per-file rows are in
    :attr:`files`; the aggregates below summarise the counted ones (text and
    image, excluding skipped files).
    """

    model: str | None
    repo: str | None
    root: str
    files: list[FileTokenCount]
    include_special: bool = False

    @property
    def counted(self) -> list[FileTokenCount]:
        """Files that contributed a token count (text + image)."""
        return [f for f in self.files if f.kind in ("text", "image")]

    @property
    def token_counts(self) -> list[int]:
        """The per-file token counts of the counted files."""
        return [f.num_tokens for f in self.counted]

    @property
    def num_files(self) -> int:
        """Total files iterated (including skipped)."""
        return len(self.files)

    @property
    def total_tokens(self) -> int:
        return sum(self.token_counts)

    @property
    def total_words(self) -> int:
        return sum(f.num_words for f in self.files)

    def by_kind(self) -> dict[str, int]:
        """File counts grouped by ``kind`` (``text`` / ``image`` / ``skipped``)."""
        out: dict[str, int] = {}
        for f in self.files:
            out[f.kind] = out.get(f.kind, 0) + 1
        return out

    def by_extension(self) -> dict[str, dict[str, int]]:
        """Per-extension ``{files, tokens}`` rollup (counted files only)."""
        out: dict[str, dict[str, int]] = {}
        for f in self.counted:
            ext = Path(f.path).suffix.lower() or "(none)"
            row = out.setdefault(ext, {"files": 0, "tokens": 0})
            row["files"] += 1
            row["tokens"] += f.num_tokens
        return out

    def stats(self) -> dict[str, float]:
        """Summary statistics of the per-file token counts."""
        cs = sorted(self.token_counts)
        if not cs:
            return {
                "files": 0,
                "total": 0,
                "min": 0,
                "max": 0,
                "mean": 0.0,
                "median": 0.0,
                "p90": 0.0,
                "p95": 0.0,
            }
        import statistics

        return {
            "files": len(cs),
            "total": sum(cs),
            "min": cs[0],
            "max": cs[-1],
            "mean": statistics.fmean(cs),
            "median": statistics.median(cs),
            "p90": _percentile(cs, 90),
            "p95": _percentile(cs, 95),
        }

    def histogram(self, bins: int = 10) -> list[tuple[float, float, int]]:
        """Bin the per-file token counts into ``(low, high, count)`` tuples."""
        cs = sorted(self.token_counts)
        if not cs:
            return []
        lo, hi = cs[0], cs[-1]
        if lo == hi:
            return [(float(lo), float(hi), len(cs))]
        width = (hi - lo) / bins
        counts = [0] * bins
        for v in cs:
            idx = min(int((v - lo) / width), bins - 1)
            counts[idx] += 1
        return [(lo + i * width, lo + (i + 1) * width, counts[i]) for i in range(bins)]

    def summary(self) -> str:
        """Return a one-line human-readable summary."""
        s = self.stats()
        kinds = self.by_kind()
        return (
            f"{self.num_files} files "
            f"({kinds.get('text', 0)} text, {kinds.get('image', 0)} image, "
            f"{kinds.get('skipped', 0)} skipped); {self.total_tokens} tokens; "
            f"per-file min {s['min']} / median {s['median']:.0f} / "
            f"mean {s['mean']:.1f} / p95 {s['p95']:.0f} / max {s['max']}"
        )


def token_distribution(
    directory: str | os.PathLike[str],
    model: str | None = None,
    *,
    tokenizer: Any | None = None,
    recursive: bool = True,
    include_special: bool = False,
    text_extensions: frozenset[str] | set[str] = DEFAULT_TEXT_EXTENSIONS,
    image_extensions: frozenset[str] | set[str] = DEFAULT_IMAGE_EXTENSIONS,
    count_images: bool = True,
    image_patch_size: int = 28,
    max_bytes: int | None = None,
    follow_symlinks: bool = False,
    cache_dir: str | os.PathLike[str] | None = None,
    repo: str | None = None,
    token: str | None = None,
    verbose: bool = False,
) -> TokenDistribution:
    """Tokenize every file under a directory and summarise the distribution.

    Walks ``directory`` (recursively by default, into subdirectories), tokenizes
    each text file as raw content (no chat template — these are documents / RAG
    chunks), estimates a token cost for each image, and returns a
    :class:`TokenDistribution` with per-file rows and aggregate statistics. Built
    for sizing a RAG corpus against a model's tokenizer (e.g. the embedding model
    ``qwen3-embedding-4b``).

    Either ``model`` or a preloaded ``tokenizer`` must be given.

    Args:
        directory: The root directory to scan.
        model: A GWDG model id / display name / ``org/name`` repo, used to load
            the tokenizer when ``tokenizer`` is not supplied.
        tokenizer: A preloaded tokenizer to use instead of loading one.
        recursive: Descend into subdirectories (default ``True``).
        include_special: Encode text with the tokenizer's special tokens
            (default ``False`` — count the pure content).
        text_extensions: Lower-case suffixes treated as UTF-8 text.
        image_extensions: Lower-case suffixes treated as images.
        count_images: Estimate image token costs (default ``True``). When
            ``False``, or when an image cannot be estimated (Pillow is missing
            or the file is unreadable), images are recorded as skipped.
        image_patch_size: Patch size for the image estimate (see
            :func:`_estimate_image_tokens`).
        max_bytes: Skip text files larger than this many bytes (``None`` = no
            limit), recording them as skipped.
        follow_symlinks: Follow symlinked files/dirs (default ``False``).
        cache_dir, repo, token: Forwarded to :func:`load_tokenizer` when a
            tokenizer must be loaded.
        verbose: Print a per-file line as it is processed.

    Returns:
        A :class:`TokenDistribution`.

    Raises:
        ValueError: If neither ``model`` nor ``tokenizer`` is given.
        NotADirectoryError: If ``directory`` is not a directory.
    """
    if tokenizer is None:
        if model is None:
            raise ValueError("Provide either a 'model' or a preloaded 'tokenizer'.")
        tokenizer = load_tokenizer(model, cache_dir=cache_dir, repo=repo, token=token)

    root = Path(directory).expanduser()
    if not root.is_dir():
        raise NotADirectoryError(f"Not a directory: {root}")

    text_exts = {e.lower() for e in text_extensions}
    image_exts = {e.lower() for e in image_extensions}
    try:
        import PIL  # noqa: F401

        _pillow = True
    except ImportError:
        _pillow = False

    paths = sorted(root.rglob("*") if recursive else root.iterdir())
    rows: list[FileTokenCount] = []
    for path in paths:
        if path.is_symlink() and not follow_symlinks:
            continue
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        ext = path.suffix.lower()

        if ext in text_exts:
            if max_bytes is not None and size > max_bytes:
                rows.append(
                    FileTokenCount(rel, "skipped", 0, 0, size, "exceeds max_bytes")
                )
            else:
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    n_tok = len(
                        tokenizer.encode(text, add_special_tokens=include_special)
                    )
                    rows.append(
                        FileTokenCount(rel, "text", n_tok, count_words(text), size)
                    )
                except Exception as exc:  # noqa: BLE001 - unreadable file -> skip
                    rows.append(
                        FileTokenCount(rel, "skipped", 0, 0, size, f"unreadable: {exc}")
                    )
        elif ext in image_exts:
            if not count_images:
                rows.append(
                    FileTokenCount(rel, "skipped", 0, 0, size, "image (not counted)")
                )
            else:
                est = _estimate_image_tokens(path, image_patch_size)
                if est is None:
                    why = "install Pillow to estimate" if not _pillow else "unreadable"
                    rows.append(
                        FileTokenCount(
                            rel, "skipped", 0, 0, size, f"image (uncounted: {why})"
                        )
                    )
                else:
                    rows.append(
                        FileTokenCount(rel, "image", est, 0, size, "image estimate")
                    )
        else:
            rows.append(
                FileTokenCount(rel, "skipped", 0, 0, size, "unsupported extension")
            )

        if verbose:
            last = rows[-1]
            print(f"  {last.kind:8} {last.num_tokens:>8}  {last.path}")

    resolved_repo = repo
    if resolved_repo is None and model is not None:
        try:
            resolved_repo = resolve_repo(model)
        except ValueError:
            resolved_repo = None

    return TokenDistribution(
        model=model,
        repo=resolved_repo,
        root=str(root),
        files=rows,
        include_special=include_special,
    )
