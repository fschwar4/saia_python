# AGENTS.md — saia-python

Shared, tool-neutral guidance for agents and developers working in this repo.
Read directly by tools that support `AGENTS.md`, and by Claude Code via the
`@AGENTS.md` import in `CLAUDE.md`, which holds nothing else. Keep it accurate;
update when a convention changes.

> **This is a PUBLIC repository** (AGPL-3.0-only; published to PyPI + Zenodo).
> This file is **committed and shared** — the single source of truth for project
> instructions; it travels to every clone/teammate via git. Therefore: **no
> secrets, no API keys, no downstream details and nothing from private
> communication** here (see "Public repository: no downstream details" below).

## What this is

A Python wrapper for the **GWDG SAIA** platform REST API (chat, ARCANA RAG,
documents, models, voice, OpenAI-compat). Library only — **no HTTP
server of its own**. The **sync core uses `requests`**; a **native async layer**
(`saia_python.aio`, added in v0.9.0) is backed by `httpx.AsyncClient` and pulled
in only via the optional `[async]` extra.

- **Package:** `saia_python/` (services: `chat`, `completions`,
  `responses_api`, `messages`, `arcana`, `documents`, `models`, `voice`; plus
  `openai_compat`, `rate_limits`, `auth`; `client.py` is the entry point). Async twins live in `aio.py` + `_async_*.py`.
  A rule both sides need lives once, in a helper without I/O that both call
  (`_payloads.py`, `_rate_limit_probe.py`, the functions in `models.py`);
  `tests/test_sync_async_parity.py` runs the same input through both. The
  services inherit setup and transport call from `Service` (`_service.py`) and
  `_AsyncService` (`aio.py`).
  Routes that generate text share one transport (`_http.post_generation`, async
  `_async_http.apost_generation`) and build their bodies in `_payloads.py`.
  Their calls are named `.create()`, as in the vendor SDKs; chat's is
  `client.chat.completions.create(...)`. Docs and examples use that form; the
  older `client.chat.completions(...)` stays as an alias. Each of `/completions`,
  `/responses` and `/messages` has an opt-in live check
  (`tests/test_live_*_route.py`, listed in `docs/testing.rst`); run them before
  a release when a key is available locally (ADR-0008).
- **`responses.py`** — helpers that read chat, completion, Responses API and
  Messages API results and streams, native dicts and SDK objects alike
  (`text_of`, `reasoning_of`, `iter_text`, `aiter_text`, `usage_of`); **not** a
  wrapper for OpenAI's Responses API. That wrapper is **`responses_api.py`**
  (`client.responses`). As of 2026-11-20, GWDG's documentation does not list
  `/responses`; the route works and answers with genuine Responses API
  objects (checked live that day). To re-check:
  `SAIA_RESPONSES_LIVE=1 pytest tests/test_live_responses_route.py`.
- **`messages.py`** — Anthropic's Messages format on `/messages`
  (`client.messages`), native, without the Anthropic SDK; `max_tokens` is
  required. As of 2026-11-22, GWDG's documentation does not list
  `/messages`; the route works (checked live that day). To re-check:
  `SAIA_MESSAGES_LIVE=1 pytest tests/test_live_messages_route.py`.
- **`mcp_servers=` on chat** (`_payloads.apply_mcp_servers`) — lets the model call
  public MCP servers; SAIA runs the calls. Field and gateway header belong
  together: without the header SAIA ignores the field silently. As of 2026-12-29,
  GWDG's documentation does not list the field. To re-check:
  `SAIA_CHAT_MCP_LIVE=1 pytest tests/test_live_chat_mcp.py`.
- **`structured.py`** — structured output: a Pydantic v2 model in, a validated
  instance out (`chat.completions_structured`, built on `response_format_for` +
  `parse_structured`). SAIA (vLLM) enforces the `json_schema` server-side, so
  there is no retry loop; reasoning models need `max_tokens` headroom. Pydantic
  is imported lazily, never at package import. To re-check:
  `SAIA_STRUCTURED_LIVE=1 pytest tests/test_live_structured.py`.
- **`arcana_references.py`** — the GWDG ARCANA reference-citation grammar, for
  complete answers and streams (`ReferencesSplitter`); consumed by downstream
  RAG adapters. Treat its public shape as an API contract: add, never change
  (derived data as read-only properties, new data as fields with a default
  at the end).
- **`tokenizer/`** — downloads and loads the Hugging Face tokenizers of the
  open-weight models and counts tokens with their chat templates; `tiktoken` only
  serves the external OpenAI models. The libraries are in the optional
  `[tokenizer]` extra, imported lazily; `[test]`/`dev` do **not** pull them, so
  the tests use fakes. Split by task into private submodules; import from
  `saia_python.tokenizer`, and patch a name in the submodule that uses it.
- API key is auto-discovered from `SAIA_API_KEY` env → `.saia_api` → `.env`
  (all gitignored). **Never** hardcode or print a key.

## Environment & versions

- `requires-python = ">=3.10"`; CI runs the whole range. Code must parse/run on
  3.10 (e.g. no backslash in an f-string expression part — PEP 701 is 3.12+).
- Dev install: `pip install -e ".[dev]"` (bundles `test,docs,lint`). Async work:
  add the `[async]` extra. Version is in `pyproject.toml` under `[project] version`.

## CI gates (must pass — `.github/workflows/`)

- **`ruff format --check`** and **`ruff check`** (`quality.yml`) — run
  `ruff format saia_python tests` before committing.
- **`mypy`** (`quality.yml`) — the package ships `py.typed`; keep it typed.
- **`pytest`** with coverage (`tests.yml`). Tests must not need a real key or the
  network — mock SAIA calls. Live checks are opt-in behind a `SAIA_*_LIVE`
  environment variable (skipped by default), like `SAIA_TOKENIZER_LIVE`.

## Release process

Two-commit convention (code, then a standalone version bump committed as
`release: vX.Y.Z`), annotated-tag the release commit
(`git tag -a vX.Y.Z -m "vX.Y.Z — <summary>"`, the same text as the Release
title), SemVer. The changelog is **`docs/CHANGELOG.md`** (Keep a Changelog
format) and is the **source of truth**: at release, promote its `[Unreleased]`
entries into a dated section, then **copy that section verbatim into the GitHub
Release body** (`gh release create vX.Y.Z --notes-file …`) so the file and the
release note never drift. Full steps: `docs/dev_notes.rst`. **PyPI + Zenodo
publish only fires on a *published* GitHub Release** (`publish.yml` → `on:
release: [published]`, PyPI trusted publishing via OIDC, environment `pypi` —
**no stored token**). A plain `git tag`/push alone does **not** publish; you must
create + publish the Release.

## Conventions

- Conventional Commits; **no `Co-Authored-By` trailer**.
- **Git commands start with `cd` to the repository root**, whether an agent
  runs them or hands them to a person, e.g.
  `cd /abs/path/to/saia_python && git status`. Use the absolute path of the
  checkout (or worktree) the command acts on, and chain with `&&` so a failed
  `cd` never runs git in the wrong directory.
- Keep the pinned dependency of any downstream consumer explicit — never float a
  consumer to `@main`.
- More: `README.md` (Quick Start, Supported Services, Repository Structure) and
  the Sphinx docs under `docs/` (`pip install -e ".[docs]"`).

## Public repository: no downstream details

Everything committed here stays public for good. That covers the GitHub history,
every Zenodo snapshot and every PyPI release, and past releases cannot be edited.
So nothing in this repo may describe a project that *uses* saia-python, and
nothing may come from private communication.

**Where the rule applies:**
- code, docstrings, comments, tests and fixtures;
- the README, the docs, ADRs, proposals and notebooks, including notebook
  metadata;
- the CHANGELOG, commit messages, release notes and PR texts.

**What it rules out:**
- names of downstream projects, products, services, companies or deployments;
- usage figures (number of users, requests, documents) and domain details of a
  deployment;
- rule numbers, ADR numbers, file paths, versions or commit hashes from other
  repositories;
- absolute local paths (`/Users/…`, `/home/…`), user names, and environment or
  kernel names. Notebooks keep the generic `Python 3` kernel name.
- anything copied from another repository's private instructions.
- content from emails, chats, support requests or other private
  correspondence, and descriptions of internal workflows: who was asked what, a
  pending inquiry with the API provider, an awaited answer, or the state of the
  maintainer's own accounts and keys. A fact about the API goes in only when it
  can be checked against the live service or the provider's public
  documentation, written as that check with its date (e.g. "seen 2026-11-19"),
  never sourced to private correspondence.

Describe consumers generically, e.g. "a downstream gateway", "a proxy" or "a
document-ingestion pipeline". Give the technical reason for a change, not the
name of whoever needs it. The rule applies just the same when you work on
saia-python from a session in another repository.

**The only exception** is a showcase project: it may be named (e.g. in a "Used
by" section) once the maintainer has explicitly approved that specific mention
beforehand; an agent needs that approval in the current conversation. Without
such approval the rule covers every project.

**Guards:**
- Before handing over any commit, release note or PR text, check the staged
  diff and the message against the list above.
- `tests/test_public_repo_hygiene.py` checks the generic patterns in CI.
- Maintainers also run a local pre-commit and commit-msg hook with a private
  denylist. The denylist is kept outside the repository and never committed.
- Bypass the hook (`--no-verify`), or suggest bypassing it, only for an
  approved exception.
