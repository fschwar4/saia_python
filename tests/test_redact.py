"""A failing test must not print the developer's real credentials."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from ._redact import redact

ROOT = Path(__file__).resolve().parent.parent
SECRET = "k3yForTestsOnly0123456789abcdef"  # made up


@pytest.mark.parametrize(
    "text, expected",
    [
        (f"Bearer {SECRET}!", "Bearer <redacted>!"),
        (f"'{SECRET[:12]}...{SECRET[-10:]}'", "'<redacted>...<redacted>'"),
        (f"{SECRET[:7]} is too short to tell", f"{SECRET[:7]} is too short to tell"),
        ("nothing here", "nothing here"),
    ],
)
def test_redact_blanks_the_secret_and_its_parts(text, expected):
    assert redact(text, [SECRET]) == expected


def test_a_failing_test_does_not_print_the_key(tmp_path):
    (tmp_path / ".saia_api").write_text(SECRET + "\n")
    failing = tmp_path / "test_live_fails.py"  # the name lets it see the real key
    failing.write_text(
        "from saia_python import load_api_key\n"
        "def test_it():\n"
        "    key = load_api_key()\n"
        "    print('printed', key)\n"
        "    assert {'Authorization': key} == {}\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("SAIA_")}
    env |= {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    env["PYTHONPATH"] = str(ROOT)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-l", "-p", "tests._redact", str(failing)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    output = run.stdout + run.stderr
    assert run.returncode == 1, output
    assert "printed <redacted>" in output
    assert SECRET[:8] not in output


def test_offline_tests_find_no_credentials():
    from saia_python import load_api_key, load_hf_token

    with pytest.raises(ValueError, match="No SAIA API key found"):
        load_api_key()
    assert load_hf_token() is None
