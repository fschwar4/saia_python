"""The FutureWarning about GWDG switching the ARCANA API off."""

import asyncio
import warnings
from unittest.mock import MagicMock

import pytest

from saia_python import SAIAClient, apply_arcana_fields

MESSAGE = "GWDG switches off the ARCANA API"


def _switch_off_warnings(record) -> list:
    return [w for w in record if str(w.message).startswith(MESSAGE)]


def test_client_arcana_warns_once_at_the_callers_line():
    client = SAIAClient(api_key="test")
    with pytest.warns(FutureWarning, match=MESSAGE) as record:
        client.arcana  # noqa: B018
        client.arcana  # noqa: B018  (the service is built once)
    (warning,) = _switch_off_warnings(record)
    assert warning.filename == __file__


def test_a_call_deep_inside_the_package_is_still_attributed_to_the_caller():
    client = SAIAClient(api_key="test")
    client._session = MagicMock()
    with pytest.warns(FutureWarning, match=MESSAGE) as record:
        client.health_check(verbose=True)  # asks ARCANA through client.arcana
    (warning,) = _switch_off_warnings(record)
    assert warning.filename == __file__


def test_async_client_arcana_warns_at_the_callers_line():
    pytest.importorskip("httpx")
    from saia_python.aio import AsyncSAIAClient

    async def use() -> None:
        async with AsyncSAIAClient(api_key="test") as client:
            client.arcana  # noqa: B018

    with pytest.warns(FutureWarning, match=MESSAGE) as record:
        asyncio.run(use())
    (warning,) = _switch_off_warnings(record)
    assert warning.filename == __file__


def test_async_arcana_chat_adds_no_second_warning():
    httpx = pytest.importorskip("httpx")
    from saia_python.aio import AsyncArcanaService

    sent = []

    def answer(request):
        sent.append(request)
        return httpx.Response(200, json={"choices": []})

    async def use() -> None:
        transport = httpx.MockTransport(answer)
        async with httpx.AsyncClient(transport=transport) as http:
            service = AsyncArcanaService(http, "https://example.com/v1", "test")
            await service.chat("m", [], "owner/kb")

    with pytest.warns(FutureWarning, match=MESSAGE) as record:
        asyncio.run(use())
    assert len(sent) == 1
    assert len(_switch_off_warnings(record)) == 1


def test_apply_arcana_fields_warns():
    with pytest.warns(FutureWarning, match=MESSAGE) as record:
        apply_arcana_fields({"model": "m"}, "owner/kb")
    (warning,) = _switch_off_warnings(record)
    assert warning.filename == __file__


def test_using_other_services_does_not_warn():
    client = SAIAClient(api_key="test")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        client.chat  # noqa: B018
        client.models  # noqa: B018
        client.documents  # noqa: B018


def test_the_documented_filter_silences_it():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        warnings.filterwarnings("ignore", message=MESSAGE, category=FutureWarning)
        apply_arcana_fields({"model": "m"}, "owner/kb")
