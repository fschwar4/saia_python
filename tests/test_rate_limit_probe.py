"""Tests for RateLimitProbe: the decisions of get_rate_limits(), without I/O.

Both clients drive this one object, so the rules are tested here once.
``test_client.py`` and ``test_async_client.py`` check that each client sends
the probe and hands the answer back; ``test_sync_async_parity.py`` runs the
two side by side.
"""

import logging

import pytest

from saia_python import RateLimitInfo
from saia_python._rate_limit_probe import RateLimitProbe
from saia_python.exceptions import AuthenticationError

from ._async_fakes import FakeAsyncResponse
from ._rate_limit_headers import CURRENT_OK

_LOG = logging.getLogger("saia_python.test_probe")


def _probe() -> RateLimitProbe:
    return RateLimitProbe("https://example.com/v1", _LOG)


def _resp(status_code, headers=None):
    return FakeAsyncResponse(status_code, headers=headers, text="x")


def test_the_probe_goes_to_chat_completions():
    assert _probe().url == "https://example.com/v1/chat/completions"


def test_an_explicit_model_needs_no_listing_and_is_not_kept():
    probe = _probe()
    assert not probe.needs_models("mine")
    assert probe.body("mine") == {"model": "mine"}
    assert probe.picked is None


def test_a_model_is_picked_once_and_kept():
    probe = _probe()
    assert probe.needs_models(None)
    probe.pick([{"id": "img", "output": ["image"]}, {"id": "chat"}])
    assert probe.picked == "chat"
    assert not probe.needs_models(None)
    assert probe.body(None) == {"model": "chat"}


def test_an_explicit_model_wins_over_the_picked_one():
    probe = _probe()
    probe.pick([{"id": "picked"}])
    assert probe.body("mine") == {"model": "mine"}


def test_no_model_to_name_warns_and_gives_no_body(caplog):
    probe = _probe()
    probe.pick([])
    with caplog.at_level(logging.WARNING, logger=_LOG.name):
        assert probe.body(None) is None
    assert "listed no model" in caplog.text
    assert caplog.records[0].name == _LOG.name  # the client's logger is used


def test_read_parses_the_headers_of_the_expected_400():
    info = _probe().read(_resp(400, CURRENT_OK), {"model": "m"}, picked=True)
    assert (info.limit_10s, info.remaining_10s) == (10, 9)


@pytest.mark.parametrize("status", [401, 403])
def test_read_raises_on_a_bad_key(status):
    with pytest.raises(AuthenticationError):
        _probe().read(_resp(status), {"model": "m"}, picked=False)


def test_missing_headers_warn_and_drop_a_picked_model(caplog):
    probe = _probe()
    probe.pick([{"id": "gone"}])
    with caplog.at_level(logging.WARNING, logger=_LOG.name):
        info = probe.read(_resp(404), {"model": "gone"}, picked=True)
    assert info == RateLimitInfo()
    assert "HTTP 404, model 'gone'" in caplog.text
    assert probe.picked is None
    assert probe.needs_models(None)  # the next call picks again


def test_missing_headers_for_an_explicit_model_keep_the_picked_one():
    probe = _probe()
    probe.pick([{"id": "picked"}])
    probe.read(_resp(404), {"model": "mine"}, picked=False)
    assert probe.picked == "picked"


def test_headers_keep_the_picked_model():
    probe = _probe()
    probe.pick([{"id": "picked"}])
    probe.read(_resp(400, CURRENT_OK), {"model": "picked"}, picked=True)
    assert probe.picked == "picked"
