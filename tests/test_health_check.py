"""Tests for health_check, sync and async: /models decides, ARCANA is reported."""

import asyncio
import warnings
from unittest.mock import MagicMock

import pytest
import requests

from saia_python import SAIAClient

ARCANA_OK = 204


def _response(status: int, body: object = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp.json = lambda: body  # type: ignore[method-assign]
    return resp


def _sync(models: int, arcana: int | Exception, *, verbose: bool):
    """Run SAIAClient.health_check; return its result and the URLs it asked."""
    urls = []

    def get(url, **kwargs):
        urls.append(url)
        if url.endswith("/models"):
            return _response(models, {"data": [{"id": "m1"}, {"id": "m2"}]})
        if isinstance(arcana, Exception):
            raise arcana
        return _response(arcana)

    client = SAIAClient(api_key="k", base_url="https://x/v1")
    client._session = MagicMock()
    client._session.get.side_effect = get
    return client.health_check(verbose=verbose), urls


def _async(models: int, arcana: int | Exception, *, verbose: bool):
    """The same for AsyncSAIAClient."""
    httpx = pytest.importorskip("httpx")
    from saia_python.aio import AsyncSAIAClient

    urls = []

    def answer(request):
        urls.append(str(request.url))
        if request.url.path.endswith("/models"):
            return httpx.Response(models, json={"data": [{"id": "m1"}, {"id": "m2"}]})
        if isinstance(arcana, Exception):
            raise arcana
        return httpx.Response(arcana)

    async def run():
        client = AsyncSAIAClient(api_key="k", base_url="https://x/v1")
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        async with client:
            return await client.health_check(verbose=verbose)

    return asyncio.run(run()), urls


both = pytest.mark.parametrize("check", [_sync, _async], ids=["sync", "async"])


@both
@pytest.mark.parametrize("models, expected", [(200, True), (401, False), (502, False)])
def test_only_models_is_asked_and_decides(check, models, expected):
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)  # no ARCANA, no warning
        result, urls = check(models, ARCANA_OK, verbose=False)
    assert result is expected
    assert urls == ["https://x/v1/models"]


@both
@pytest.mark.parametrize(
    "models, arcana, summary",
    [
        (200, ARCANA_OK, "OK: /models lists 2 models. ARCANA answers."),
        (200, 502, "OK: /models lists 2 models. ARCANA does not answer (HTTP 502)."),
        (401, ARCANA_OK, "Not OK: /models failed, see 'error'. ARCANA answers."),
        (
            401,
            502,
            "Not OK: /models failed, see 'error'. ARCANA does not answer (HTTP 502).",
        ),
    ],
)
def test_verbose_reports_every_combination(check, models, arcana, summary):
    details, _ = check(models, arcana, verbose=True)
    models_ok, arcana_ok = models == 200, arcana == ARCANA_OK
    error = details.pop("error")
    assert (error is None) is models_ok
    assert details == {
        "ok": models_ok,
        "summary": summary,
        "base_url": "https://x/v1",
        "models_ok": models_ok,
        "model_count": 2 if models_ok else 0,
        "arcana_ok": arcana_ok,
        "arcana_error": None if arcana_ok else "HTTP 502",
    }


@both
def test_verbose_names_the_exception_when_arcana_is_unreachable(check):
    details, _ = check(200, ConnectionError("refused"), verbose=True)
    assert details["ok"] is True
    assert details["arcana_error"] == "ConnectionError: refused"
