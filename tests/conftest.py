"""Shared by all tests: no real credentials in, none out."""

import os

import pytest

from ._redact import pytest_configure, pytest_runtest_makereport  # noqa: F401


@pytest.fixture(autouse=True)
def _no_real_credentials(request, monkeypatch, tmp_path_factory):
    """Hide the developer's key files and variables from the offline tests.

    The library looks in the environment, the working directory and the home
    directory. Offline tests get empty ones, so they neither depend on what is
    configured on this machine nor touch it. The live checks keep the real ones:
    they need the key.
    """
    if request.path.name.startswith("test_live_"):
        return
    for name in list(os.environ):
        if name.startswith("SAIA_") and not name.endswith("_LIVE"):
            monkeypatch.delenv(name)
    for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Path.home() on Windows
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))
