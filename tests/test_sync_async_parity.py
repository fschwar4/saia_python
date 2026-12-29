"""The sync and the async side answer alike where they share a rule.

Each test runs one input through both sides. The rules themselves are tested
at their helper (``test_models.py``, ``test_rate_limit_probe.py``,
``test_payloads.py``); these tests pin that both sides are wired to it, for
the cases where the two once differed.
"""

from __future__ import annotations

import asyncio
import warnings
from unittest.mock import MagicMock

import pytest

from saia_python import SAIAClient
from saia_python._service import Service
from saia_python._streaming import iter_sse
from saia_python.aio import (
    AsyncArcanaService,
    AsyncChatService,
    AsyncCompletionsService,
    AsyncMessagesService,
    AsyncModelsService,
    AsyncResponsesService,
    AsyncSAIAClient,
    AsyncSSEStream,
    _AsyncService,
)
from saia_python.arcana import ArcanaService
from saia_python.chat import ChatService
from saia_python.completions import CompletionsService
from saia_python.documents import DocumentService
from saia_python.messages import MessagesService
from saia_python.models import ModelsService
from saia_python.responses_api import ResponsesService
from saia_python.voice import VoiceService

from ._async_fakes import FakeAsyncClient, FakeAsyncResponse, rl_headers

_BASE = "https://x/v1"


def _sync_response(payload, status=200, headers=None):
    resp = MagicMock()
    resp.status_code = status
    resp.ok = status < 400
    resp.headers = headers or {}
    resp.json.return_value = payload
    return resp


def _sync_session(*payloads):
    """A session whose GET/POST answer with ``payloads`` in order."""
    session = MagicMock()
    answers = [_sync_response(p) for p in payloads]
    session.get.side_effect = list(answers)
    session.post.side_effect = list(answers)
    return session


def _async_client(*payloads):
    return FakeAsyncClient(
        responses=[
            FakeAsyncResponse(200, headers=rl_headers(), json_body=p) for p in payloads
        ]
    )


def _arcana(cls, transport):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        return cls(transport, _BASE, "KEY")


# --- models -----------------------------------------------------------------

_LISTINGS = [
    {"object": "list", "data": [{"id": "a"}, {"id": "b"}]},
    [{"id": "a"}, {"id": "b"}],
    {"id": "only"},  # a single model, no envelope
    {"error": {"message": "upstream down"}},  # an error object with HTTP 200
    {"data": None},
    {"data": [{"id": "a"}, "junk", {"id": 7}, {"modelId": "b"}, {"id": "a"}]},
]


@pytest.mark.parametrize("payload", _LISTINGS)
def test_models_list_and_list_ids_agree(payload):
    sync = ModelsService(_sync_session(payload, payload), _BASE)
    aio = AsyncModelsService(_async_client(payload, payload), _BASE)
    assert sync.list() == asyncio.run(aio.list())
    assert sync.list_ids() == asyncio.run(aio.list_ids())


def test_an_error_object_lists_no_models_on_either_side():
    payload = {"error": {"message": "upstream down"}}
    assert ModelsService(_sync_session(payload), _BASE).list() == []
    assert asyncio.run(AsyncModelsService(_async_client(payload), _BASE).list()) == []


def test_a_single_model_is_listed_on_either_side():
    payload = {"id": "only"}
    assert ModelsService(_sync_session(payload), _BASE).list() == [payload]
    assert asyncio.run(AsyncModelsService(_async_client(payload), _BASE).list()) == [
        payload
    ]


def test_list_ids_skips_junk_entries_on_either_side():
    payload = {"data": ["junk", {"id": 7}, {"id": "a"}]}
    assert ModelsService(_sync_session(payload), _BASE).list_ids() == ["a"]
    aio = AsyncModelsService(_async_client(payload), _BASE)
    assert asyncio.run(aio.list_ids()) == ["a"]


# --- get_rate_limits --------------------------------------------------------


def _probe_calls(models_payload):
    """Run get_rate_limits() on both clients; return each side's probe body."""
    sync = SAIAClient(api_key="k", base_url=_BASE)
    sync._session = MagicMock()
    sync._session.get.return_value = _sync_response(models_payload)
    sync._session.post.return_value = _sync_response({}, 400, rl_headers())
    sync_info = sync.get_rate_limits()

    fake = FakeAsyncClient(
        responses=[
            FakeAsyncResponse(200, json_body=models_payload),
            FakeAsyncResponse(400, headers=rl_headers()),
        ]
    )
    aio = AsyncSAIAClient(api_key="k", base_url=_BASE)
    aio._client = fake
    aio_info = asyncio.run(aio.get_rate_limits())

    assert sync_info == aio_info
    sync_call = sync._session.post.call_args
    return (sync_call.args[0], sync_call.kwargs["json"]), (
        fake.calls[1]["url"],
        fake.calls[1]["json"],
    )


def test_both_clients_send_the_same_probe():
    listing = {"data": [{"id": "img", "output": ["image"]}, {"id": "chat"}]}
    sync_probe, aio_probe = _probe_calls(listing)
    assert sync_probe == aio_probe == (f"{_BASE}/chat/completions", {"model": "chat"})


def test_both_clients_send_nothing_without_a_model(caplog):
    sync = SAIAClient(api_key="k", base_url=_BASE)
    sync._session = MagicMock()
    sync._session.get.return_value = _sync_response({"data": []})
    fake = FakeAsyncClient(responses=[FakeAsyncResponse(200, json_body={"data": []})])
    aio = AsyncSAIAClient(api_key="k", base_url=_BASE)
    aio._client = fake

    assert sync.get_rate_limits() == asyncio.run(aio.get_rate_limits())
    sync._session.post.assert_not_called()
    assert [c["method"] for c in fake.calls] == ["get"]
    # Each side warns under its own module's logger, as before.
    assert {r.name for r in caplog.records if "listed no model" in r.message} == {
        "saia_python.client",
        "saia_python.aio",
    }


# --- ARCANA -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["", ".", "..", "owner/..", "owner/"])
def test_arcana_get_refuses_names_that_are_no_path_segment(name):
    session, client = MagicMock(), FakeAsyncClient()
    with pytest.raises(ValueError, match="not a valid ARCANA or file name"):
        _arcana(ArcanaService, session).get(name)
    with pytest.raises(ValueError, match="not a valid ARCANA or file name"):
        asyncio.run(_arcana(AsyncArcanaService, client).get(name))
    session.get.assert_not_called()
    assert client.calls == []


@pytest.mark.parametrize(
    "name, segment",
    [("kb", "kb"), ("owner/kb", "kb"), ("owner/a/b", "a%2Fb"), ("my kb", "my%20kb")],
)
def test_arcana_get_escapes_the_name_alike(name, segment):
    session = _sync_session({"name": "kb"})
    client = _async_client({"name": "kb"})
    _arcana(ArcanaService, session).get(name)
    asyncio.run(_arcana(AsyncArcanaService, client).get(name))
    url = f"{_BASE}/arcanas/api/v1/arcana/{segment}"
    assert session.get.call_args.args[0] == client.calls[0]["url"] == url


@pytest.mark.parametrize(
    "payload, version", [({"version": "0.4.16"}, "0.4.16"), ({}, ""), ("1.2", "1.2")]
)
def test_arcana_version_reads_the_payload_alike(payload, version):
    sync = _arcana(ArcanaService, _sync_session(payload))
    aio = _arcana(AsyncArcanaService, _async_client(payload))
    assert sync.version() == asyncio.run(aio.version()) == version


# --- the services' shared setup ---------------------------------------------

_SYNC = [ChatService, CompletionsService, ResponsesService, MessagesService]
_ASYNC = [
    AsyncChatService,
    AsyncCompletionsService,
    AsyncResponsesService,
    AsyncMessagesService,
]


@pytest.mark.parametrize("cls", [*_SYNC, DocumentService, VoiceService, *_ASYNC])
def test_services_keep_their_constructor_and_repr(cls):
    transport = object()
    service = cls(transport, _BASE, retry=False)
    assert isinstance(service, (Service, _AsyncService))
    held = service._session if isinstance(service, Service) else service._client
    assert held is transport
    assert service._retry.on_rate_limit is False
    assert repr(service) == f"{cls.__name__}(base_url='{_BASE}')"


_CALLS = [
    ("/chat/completions", lambda s: s.completions.create("m", [])),
    ("/completions", lambda s: s.create("m", "p")),
    ("/responses", lambda s: s.create("m", "p")),
    ("/messages", lambda s: s.create("m", [], 8)),
]


@pytest.mark.parametrize(
    "sync_cls, async_cls, route, call",
    [
        (s, a, route, call)
        for s, a, (route, call) in zip(_SYNC, _ASYNC, _CALLS, strict=True)
    ],
)
def test_create_posts_the_same_request_on_both_sides(sync_cls, async_cls, route, call):
    session = MagicMock()
    session.post.return_value = _sync_response({"id": "r"}, headers=rl_headers())
    client = _async_client({"id": "r"})
    sync_result = call(sync_cls(session, _BASE))
    aio_result = asyncio.run(call(async_cls(client, _BASE)))
    assert sync_result == aio_result
    assert session.post.call_args.args[0] == client.calls[0]["url"] == _BASE + route
    assert session.post.call_args.kwargs["json"] == client.calls[0]["json"]


# --- streams ----------------------------------------------------------------


@pytest.mark.parametrize(
    "payload, warns",
    [
        ('{"choices": [{"delta": {"content": "private te', True),  # cut off
        ("private text", True),
        ("", False),  # an empty data line carries nothing
    ],
)
def test_an_unreadable_chunk_is_skipped_with_a_warning(payload, warns, caplog):
    lines = ['data: {"n": 1}', f"data: {payload}", 'data: {"n": 2}', "data: [DONE]"]
    response = _sync_response(None)
    response.iter_lines.return_value = iter(lines)
    fake = FakeAsyncClient(stream_responses=[FakeAsyncResponse(200, lines=lines)])

    async def _run():
        stream = await AsyncSSEStream.open(fake, "u", json={})
        return [chunk async for chunk in stream]

    chunks = list(iter_sse(response))
    assert chunks == asyncio.run(_run()) == [{"n": 1}, {"n": 2}]

    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warned) == (2 if warns else 0)  # one from each side
    assert len(set(warned)) <= 1  # in the same words
    for message in warned:
        assert f"{len(payload)} characters" in message
        assert "private" not in message  # the answer stays out of the log
