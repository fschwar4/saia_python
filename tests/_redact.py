"""Keep the developer's real credentials out of pytest's output.

The opt-in live checks need a real API key, and a failing test prints the values
it compared. ``conftest.py`` loads the hooks below, which blank every credential
found on this machine in the report of a test before pytest prints it.
"""

from __future__ import annotations

import os

import pytest

#: Runs of this many characters give a credential away. Pytest shortens long
#: values, so a report can hold a part of the key instead of all of it.
_FRAGMENT = 8
_MASK = "<redacted>"
_SECRETS = pytest.StashKey[list[str]]()


def redact(text: str, secrets: list[str]) -> str:
    """Replace every run of ``_FRAGMENT`` or more characters of a secret."""
    hidden = [False] * len(text)
    for secret in secrets:
        for i in range(len(secret) - _FRAGMENT + 1):
            fragment = secret[i : i + _FRAGMENT]
            start = text.find(fragment)
            while start != -1:
                hidden[start : start + _FRAGMENT] = [True] * _FRAGMENT
                start = text.find(fragment, start + 1)
    out: list[str] = []
    for i, char in enumerate(text):
        if not hidden[i]:
            out.append(char)
        elif i == 0 or not hidden[i - 1]:
            out.append(_MASK)
    return "".join(out)


def _find_secrets() -> list[str]:
    """The credentials the library would find on this machine."""
    from saia_python import load_api_key, load_hf_token

    found = [value for name, value in os.environ.items() if name.endswith("_API_KEY")]
    for load in (load_api_key, load_hf_token):
        try:
            found.append(load() or "")
        except ValueError:  # none configured
            pass
    return [value for value in found if len(value) >= _FRAGMENT]


def pytest_configure(config: pytest.Config) -> None:
    config.stash[_SECRETS] = _find_secrets()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item):
    outcome = yield
    report = outcome.get_result()
    secrets = item.config.stash[_SECRETS]
    text = report.longreprtext
    if (clean := redact(text, secrets)) != text:
        report.longrepr = clean
    report.sections = [
        (redact(title, secrets), redact(content, secrets))
        for title, content in report.sections
    ]
