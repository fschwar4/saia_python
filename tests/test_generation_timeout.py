"""Generating calls give up on a server that never answers.

``requests`` waits forever unless told otherwise. ``timeout=`` belongs to the
HTTP call, not into the JSON body, where SAIA would ignore it.
"""

import asyncio
import socket
import warnings

import pytest
import requests

from saia_python import SAIAClient
from saia_python._http import GENERATION_TIMEOUT

from ._async_fakes import FakeAsyncClient, FakeAsyncResponse

_CALLS = {
    "chat": lambda c, **kw: c.chat.completions.create("m", [], **kw),
    "completions": lambda c, **kw: c.completions.create("m", "p", **kw),
    "responses": lambda c, **kw: c.responses.create("m", "p", **kw),
    "messages": lambda c, **kw: c.messages.create("m", [], 8, **kw),
    "arcana": lambda c, **kw: c.arcana.chat("m", [], "o/kb", **kw),
}
every_call = pytest.mark.parametrize("call", _CALLS.values(), ids=_CALLS)
with_and_without_stream = pytest.mark.parametrize("stream", [False, True])


@pytest.fixture(autouse=True)
def _quiet():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        yield


class _Session(requests.Session):
    """Records what would be sent."""

    def post(self, url, **kwargs):
        self.sent = kwargs
        resp = requests.Response()
        resp.status_code, resp._content = 200, b"{}"
        return resp


@every_call
@with_and_without_stream
@pytest.mark.parametrize(
    "given, sent",
    [({}, GENERATION_TIMEOUT), ({"timeout": 5}, 5), ({"timeout": None}, None)],
)
def test_sync_calls_pass_the_timeout_to_requests(call, stream, given, sent):
    client = SAIAClient(api_key="k", base_url="https://x/v1")
    client._session = _Session()
    call(client, stream=stream, **given)
    assert client._session.sent["timeout"] == sent
    assert "timeout" not in client._session.sent["json"]


@every_call
@with_and_without_stream
def test_async_calls_pass_the_timeout_to_httpx(call, stream):
    httpx = pytest.importorskip("httpx")
    from saia_python.aio import AsyncSAIAClient

    def sent(**given) -> dict:
        responses = [FakeAsyncResponse(200, json_body={})]
        client = AsyncSAIAClient(api_key="k", base_url="https://x/v1")
        client._client = FakeAsyncClient(
            responses=responses, stream_responses=responses
        )
        asyncio.run(call(client, stream=stream, **given))
        (request,) = client._client.calls + client._client.stream_calls
        assert "timeout" not in request["json"]
        return request

    assert "timeout" not in sent()  # the client's own timeout applies
    assert sent(timeout=5)["timeout"] == 5
    assert sent(timeout=None)["timeout"] is None
    assert sent(timeout=(3, 5))["timeout"] == httpx.Timeout(5, connect=3)


def test_the_async_client_uses_the_same_default():
    pytest.importorskip("httpx")
    from saia_python.aio import AsyncSAIAClient

    timeout = AsyncSAIAClient(api_key="k")._client.timeout
    assert (timeout.connect, timeout.read) == GENERATION_TIMEOUT


def test_a_silent_server_does_not_block_forever():
    with socket.create_server(("127.0.0.1", 0)) as server:  # accepts, never answers
        url = f"http://127.0.0.1:{server.getsockname()[1]}/v1"
        client = SAIAClient(api_key="k", base_url=url)
        with pytest.raises(requests.exceptions.ReadTimeout):
            client.chat.completions.create("m", [], timeout=0.2)
