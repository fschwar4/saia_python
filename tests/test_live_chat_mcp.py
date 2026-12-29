"""Live check that SAIA lets the model call a public MCP server.

As of 2026-12-29, GWDG's documentation does not list the ``mcp-servers`` field
behind ``chat.completions.create(mcp_servers=...)``; it works (checked live that
day). This test tracks that, and the two limits that ``mcp_servers`` turns into
errors. It needs an API key and the network, and is gated behind the
``SAIA_CHAT_MCP_LIVE`` environment variable, so it never runs in CI::

    SAIA_CHAT_MCP_LIVE=1 pytest tests/test_live_chat_mcp.py

The server is DeepWiki, a public one without an account that GWDG's own
documentation uses as its example. The question is fixed and generic. A failure
can also mean that DeepWiki is down. ``SAIA_CHAT_MCP_LIVE_MODEL`` overrides the
model; it must support tools.
"""

from __future__ import annotations

import json
import os

import pytest

from saia_python import RateLimitError, SAIAClient, iter_text, text_of

MODEL = os.environ.get("SAIA_CHAT_MCP_LIVE_MODEL", "qwen3-30b-a3b-instruct-2507")
SERVER = "https://mcp.deepwiki.com/mcp"
# The prompt names no page, so the title can only come from the server.
MESSAGES = [
    {
        "role": "user",
        "content": "Call read_wiki_structure for the repository jlowin/fastmcp and "
        "give the title of page 1, nothing else.",
    }
]
TITLE = "FastMCP Overview"
MCP = {"enable-tools": True, "mcp-servers": [SERVER]}

pytestmark = pytest.mark.skipif(
    not os.environ.get("SAIA_CHAT_MCP_LIVE"),
    reason="set SAIA_CHAT_MCP_LIVE=1 to run the network-backed MCP check",
)


@pytest.fixture
def create():
    def call(messages=MESSAGES, **kwargs):
        try:
            return SAIAClient().chat.completions.create(
                MODEL, messages, temperature=0, max_tokens=300, retry=False, **kwargs
            )
        except RateLimitError:
            pytest.skip("rate-limited (HTTP 429); cannot tell whether MCP works")

    return call


def test_live_model_calls_the_server(create):
    text = text_of(create(mcp_servers=[SERVER]))
    assert TITLE in text
    assert "References:" not in text


def test_live_stream_marks_the_calls(create):
    chunks = list(create(mcp_servers=[SERVER], stream=True))
    assert TITLE in "".join(iter_text(chunks))
    events = [
        json.loads(call["function"]["arguments"])["event"]
        for chunk in chunks
        for choice in chunk["choices"]
        for call in choice["delta"].get("tool_calls") or ()
        if call["function"]["name"] == "mcp.event"
    ]
    assert events[:2] == ["call", "result"]


def test_live_field_is_ignored_without_the_gateway_header(create):
    # If this fails, the header is no longer needed.
    assert TITLE not in text_of(create(**MCP))


def test_live_response_format_is_still_ignored():
    # If this fails, SAIA enforces the schema and apply_mcp_servers may allow it.
    client = SAIAClient()
    client._session.headers["inference-service"] = "saia-openai-gateway"
    schema = {
        "type": "json_schema",
        "json_schema": {
            "name": "page",
            "schema": {
                "type": "object",
                "properties": {"title": {"type": "string"}},
                "required": ["title"],
            },
        },
    }
    result = client.chat.completions.create(
        MODEL, MESSAGES, temperature=0, max_tokens=300, response_format=schema, **MCP
    )
    assert not text_of(result).lstrip().startswith("{")
