"""``chat.completions.create(mcp_servers=...)``, sync and async.

SAIA needs the body field *and* the gateway header; without the header it
answers 200 as if no server had been named. The requests are therefore checked
as they leave the HTTP library, with the client's own headers merged in.
"""

import asyncio
import json

import pytest
import requests
from pydantic import BaseModel

from saia_python import SAIAClient, text_of
from saia_python.arcana_references import drop_empty_references

URL = "https://mcp.example.com/mcp"
MESSAGES = [{"role": "user", "content": "hi"}]
EMPTY_BLOCK = "\n-----------------------------------------\nReferences:\n\n"
FUNCTION_TOOL = {"type": "function", "function": {"name": "f", "parameters": {}}}


class Answer(BaseModel):
    value: str


def _payload(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


class _Adapter(requests.adapters.BaseAdapter):
    """Records each prepared request and answers with a fixed body."""

    def __init__(self, body: bytes):
        super().__init__()
        self.body, self.sent = body, []

    def send(self, request, **kwargs):
        self.sent.append((dict(request.headers), json.loads(request.body)))
        resp = requests.Response()
        resp.status_code, resp.request, resp.url = 200, request, request.url
        resp._content = self.body
        return resp

    def close(self):
        pass


def _sync(method="create", *args, content="ok", **kwargs):
    """Call a sync chat method; return the result and the requests sent."""
    client = SAIAClient(api_key="k", base_url="https://x/v1")
    adapter = _Adapter(json.dumps(_payload(content)).encode())
    client._session.mount("https://", adapter)
    target = client.chat.completions if method == "create" else client.chat
    return getattr(target, method)("m", MESSAGES, *args, **kwargs), adapter.sent


def _async(method="create", *args, content="ok", **kwargs):
    """The same with the async client."""
    httpx = pytest.importorskip("httpx")
    from saia_python.aio import AsyncSAIAClient

    sent = []

    def answer(request):
        sent.append((dict(request.headers), json.loads(request.content)))
        return httpx.Response(200, json=_payload(content))

    async def run():
        async with AsyncSAIAClient(api_key="k", base_url="https://x/v1") as client:
            client._client._transport = httpx.MockTransport(answer)
            target = client.chat.completions if method == "create" else client.chat
            return await getattr(target, method)("m", MESSAGES, *args, **kwargs)

    return asyncio.run(run()), sent


both = pytest.mark.parametrize("call", [_sync, _async], ids=["sync", "async"])


def _lower(headers: dict) -> dict:
    return {name.lower(): value for name, value in headers.items()}


@both
@pytest.mark.parametrize("stream", [False, True])
def test_sends_both_fields_and_the_gateway_header(call, stream):
    _, [(headers, body)] = call(
        mcp_servers=[URL], stream=stream, **{"enable-tools": False}
    )
    assert body["mcp-servers"] == [URL]
    assert body["enable-tools"] is True  # not switched off by a stray key
    assert "mcp_servers" not in body  # SAIA would ignore the Python spelling
    headers = _lower(headers)
    assert headers["inference-service"] == "saia-openai-gateway"
    assert headers["authorization"] == "Bearer k"


@both
@pytest.mark.parametrize("mcp_servers", [None, []])
def test_without_servers_the_request_is_an_ordinary_chat(call, mcp_servers):
    result, [(headers, body)] = call(mcp_servers=mcp_servers, content="a" + EMPTY_BLOCK)
    assert body == {"model": "m", "messages": MESSAGES}
    assert "inference-service" not in _lower(headers)
    assert text_of(result) == "a" + EMPTY_BLOCK  # untouched


@both
def test_the_empty_references_block_is_dropped(call):
    result, _ = call(mcp_servers=[URL], content="Two pages.\n\n- a\n- b" + EMPTY_BLOCK)
    assert text_of(result) == "Two pages.\n\n- a\n- b"
    assert "_rate_limits" in result


@pytest.mark.parametrize(
    "content",
    [
        "a" + EMPTY_BLOCK + "[RREF1] doc.md (0.3)\nbody\n",
        "References: none",
        "plain\n---\nmore",
        None,
    ],
)
def test_other_content_stays_as_it_is(content):
    assert drop_empty_references(_payload(content)) == _payload(content)


@both
@pytest.mark.parametrize("bad", [URL, [{"url": URL}], [URL, None]])
def test_only_url_strings_are_taken(call, bad):
    with pytest.raises(TypeError, match="list of URL strings"):
        call(mcp_servers=bad)


@both
@pytest.mark.parametrize(
    "extra, named",
    [
        ({"tools": [FUNCTION_TOOL]}, "function tools"),
        ({"response_format": {"type": "json_object"}}, "response_format"),
    ],
)
def test_what_saia_would_ignore_is_refused(call, extra, named):
    with pytest.raises(ValueError, match=f"ignores {named}"):
        call(mcp_servers=[URL], **extra)
    call(**extra)  # fine without MCP servers


@both
def test_structured_output_is_refused(call):
    with pytest.raises(ValueError, match="response_format"):
        call("completions_structured", Answer, mcp_servers=[URL])
