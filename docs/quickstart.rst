Getting Started
===============

Installation
------------

.. code-block:: bash

   pip install saia-python

Or install from source:

.. code-block:: bash

   git clone https://github.com/fschwar4/saia_python.git
   cd saia_python
   pip install -e .


Authentication
--------------

The library resolves the API key automatically from the following sources,
checked in order:

1. ``SAIA_API_KEY`` environment variable
2. ``.saia_api`` file (current directory, then home directory) containing the raw key
3. ``.env`` file (current directory, then home directory) with ``SAIA_API_KEY=...``;
   a ``.env`` that does not set the key is passed over

API keys are obtained through the `KISSKI LLM Service booking page <https://kisski.gwdg.de/leistungen/2-02-llm-service/>`_.


Username
--------

The username corresponds to your Academic Cloud account and serves as the
owner prefix in ARCANA IDs (e.g. ``saiauser123`` in ``saiauser123/My-Arcana``).
It can be set via the ``SAIA_USERNAME`` environment variable, ``.env``, or
``config.toml``:

.. code-block:: python

   from saia_python import load_username

   username = load_username()


ARCANA IDs
----------

.. warning::

   GWDG switches the ARCANA API off in the second quarter of 2027. See
   :doc:`/arcana_switch_off`.

ARCANA IDs are resolved from ``.env``, ``config.toml``, and environment
variables via :func:`~saia_python.load_arcana_ids`.

Use ``config.toml`` for multiple IDs:

.. code-block:: toml

   [saia.arcana]
   default = "username/My-Default-Arcana"
   ids = ["username/First-Arcana", "username/Second-Arcana"]

Or set a single default in ``.env``:

.. code-block:: text

   SAIA_ARCANA_ID=username/My-Arcana

.. code-block:: python

   from saia_python import load_arcana_ids

   arcana_ids = load_arcana_ids()
   # {'default': 'username/My-Arcana', '0': 'username/First', ...}

The full priority chain is documented in :doc:`implementation`.
The distinction between ``.env`` and ``config.toml`` is described in
:doc:`configuration`.

.. note::

   Management endpoints (``get``, ``upload``) accept both the full
   ``owner/name`` format and the plain name. The owner prefix is stripped
   automatically. The chat endpoint requires the full ``owner/name`` format.


OOP Interface
-------------

.. code-block:: python

   from saia_python import SAIAClient

   client = SAIAClient()

   # Connectivity + auth check: True if GET /models answers. verbose=True
   # returns a diagnostic dict that also says whether ARCANA answers.
   client.health_check()
   print(client.health_check(verbose=True)["summary"])

   # Models
   client.models.list_ids()

   # Chat completion
   client.chat.completions.create(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[{"role": "user", "content": "Hello!"}],
   )

   # Streaming
   for chunk in client.chat.completions.create(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[{"role": "user", "content": "Count to 5."}],
       stream=True,
   ):
       choices = chunk.get("choices", [])
       if choices:
           print(choices[0].get("delta", {}).get("content", ""), end="")

   # Voice AI
   client.voice.transcribe("audio.wav", language="de")
   client.voice.translate("audio.wav")

   # Non-blocking: wait=False returns a concurrent.futures.Future, so the
   # call doesn't block. Resolve it later with .result() (re-raises errors).
   future = client.voice.transcribe("audio.wav", wait=False)
   transcript = future.result()

   # ARCANA (RAG) — switched off by GWDG in the second quarter of 2027
   from saia_python import load_arcana_ids
   arcana_ids = load_arcana_ids()

   client.arcana.list()
   print(client.arcana.info(arcana_ids["default"]))

   client.arcana.upload(arcana_ids["default"], "document.pdf")
   client.arcana.upload_directory(arcana_ids["default"], "path/to/docs/")
   client.arcana.upload_directory(
       arcana_ids["default"], "path/to/docs/", pattern="*.pdf", recursive=True
   )
   client.arcana.list_files(arcana_ids["default"])
   client.arcana.delete_file(arcana_ids["default"], "document.pdf")

   client.arcana.generate_index(arcana_ids["default"])
   client.arcana.delete_index(arcana_ids["default"])

   # End-to-end: create a new arcana, upload a directory, build the
   # index — one call. The UUID-suffixed name from create() flows
   # through to upload + index automatically.
   result = client.arcana.setup_from_directory(
       "MyKB", "./markdown/",
       pattern="**/*.md",
       update_toml=True, toml_label="my_kb",
   )
   print(result["arcana"]["id"])      # owner/MyKB-<uuid>
   print(len(result["uploads"]))      # number of files uploaded
   print(result["index"])             # final index status

   response = client.arcana.chat(
       model="deepseek-v4-flash-0731",
       messages=[{"role": "user", "content": "Summarize the document."}],
       arcana_id=arcana_ids["default"],
   )

   # Pull the assistant text out of any chat / arcana response.
   # Safe against empty `choices` and missing `content` fields —
   # returns "" + logs a warning rather than raising.
   from saia_python import text_of
   print(text_of(response))

   # Rate limits
   print(client.get_rate_limits())

``client.chat.completions.create(...)`` matches the OpenAI SDK: the same call
through the SDK only adds ``openai.``, as in
``client.openai.chat.completions.create(...)`` (see `OpenAI SDK
Integration`_). The older form without ``.create``,
``client.chat.completions(...)``, does the same and keeps working.

.. note::

   With ``meta-llama-3.1-8b-instruct``, send a system message. Without one,
   SAIA's prompt template for this model adds a default system prompt about
   tool calling, and the model may answer as if it had tools (seen
   2026-11-22). On chat an empty system message suffices
   (``{"role": "system", "content": ""}``). On ``/messages`` and
   ``/responses`` an empty ``system`` or ``instructions`` is dropped, so give
   it some text there. That is why the chat examples here use
   ``qwen3-30b-a3b-instruct-2507``, which is not affected.


Every call that generates text takes a ``timeout`` in seconds, or as ``(connect,
read)`` seconds. The default is ``300``: the call gives up when the server stays
silent for five minutes. An answer that keeps streaming may take longer. Raise it
for a long answer without ``stream=True``; ``None`` waits forever:

.. code-block:: python

   client.chat.completions.create(model=..., messages=[...], timeout=900)

``client.voice`` and ``client.documents`` take the same ``timeout``. The answer comes
in one piece, so raise it for a long recording or document.

``client.arcana.upload()``, ``upload_files()`` and ``upload_directory()`` take it,
too. Files are sent one after the other, and the limit holds for each file, not for
the whole batch. In ``sync_directory()`` and ``setup_from_directory()`` it is called
``upload_timeout``:

.. code-block:: python

   client.arcana.upload_directory(arcana_id, "path/to/docs/", timeout=900)

The time limits sending the request and waiting for the answer separately. In a
``(connect, read)`` pair, the connect part also covers sending (without ``async``),
so keep it large enough for big files and images.


Tool Use (Function Calling)
---------------------------

The SAIA API follows the OpenAI tool-calling protocol. Tools are defined as
JSON schemas; the model decides when to invoke them:

.. code-block:: python

   import json

   tools = [{
       "type": "function",
       "function": {
           "name": "get_weather",
           "description": "Get the current weather for a city.",
           "parameters": {
               "type": "object",
               "properties": {"city": {"type": "string"}},
               "required": ["city"],
           },
       },
   }]

   response = client.chat.completions.create(
       model="deepseek-v4-flash-0731",
       messages=[{"role": "user", "content": "Weather in Berlin?"}],
       tools=tools,
   )

   msg = response["choices"][0]["message"]
   if msg.get("tool_calls"):
       tc = msg["tool_calls"][0]
       args = json.loads(tc["function"]["arguments"])
       result = {"temp_c": 18, "condition": "partly cloudy"}

       final = client.chat.completions.create(
           model="deepseek-v4-flash-0731",
           messages=[
               {"role": "user", "content": "Weather in Berlin?"},
               msg,
               {"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result)},
           ],
           tools=tools,
       )
       print(final["choices"][0]["message"]["content"])

Not every model takes tools. ``eurollm-22b-instruct-2512`` and
``qwen3-omni-30b-a3b-instruct`` answer normally, but reject a request with
``tools`` (seen 2027-01-01); the call raises an
:class:`~saia_python.APIError`. ``client.models.list_tool_capable()`` finds the
models that do, with one request per model.


.. _mcp-servers:

MCP Servers
-----------

The model can call the tools of public MCP servers (Model Context Protocol)
while it answers. Name their URLs in ``mcp_servers``:

.. code-block:: python

   from saia_python import text_of

   response = client.chat.completions.create(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[{
           "role": "user",
           "content": "Which wiki pages exist for the repository jlowin/fastmcp?",
       }],
       mcp_servers=["https://mcp.deepwiki.com/mcp"],
   )
   print(text_of(response))

SAIA connects to the servers, runs the calls and returns the finished answer, so
there is no tool loop to write. The model must support tools. The async client
takes the same parameter.

.. warning::

   What the model sends to an MCP server leaves GWDG, and that can include parts
   of the conversation. What the server returns goes into the model's context.
   Name only servers you trust.

What to know (seen 2026-12-29):

- **Not documented by GWDG.** The library sends the field ``mcp-servers`` with the
  gateway header, as GWDG's public
  `Chat AI backend <https://github.com/gwdg/chat-ai/blob/7a5bf3b3fd9436071cb9b9d432731c1b51328b42/back/service.mjs>`_
  does. It may change without notice.
- **URLs only.** SAIA takes no settings per server, so a server that needs an
  ``Authorization`` header cannot be used, nor one that only your machine can
  reach. If SAIA cannot connect, the call raises an
  :class:`~saia_python.APIError` that names the server.
- **Not with function tools or a response format.** SAIA ignores both in such a
  request without saying so. The library raises a ``ValueError`` instead; that
  includes ``completions_structured``.
- **Streams show the calls** as ``tool_calls`` named ``mcp.event``. They report
  what happened and need no answer; :func:`~saia_python.iter_text` skips them.
- **Only this route.** ``client.responses`` and ``client.messages`` answered as if
  no server had been named.

With the OpenAI SDK, set the parts yourself:

.. code-block:: python

   client.openai.chat.completions.create(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[...],
       extra_body={"enable-tools": True, "mcp-servers": ["https://mcp.deepwiki.com/mcp"]},
       extra_headers={"inference-service": "saia-openai-gateway"},
   )


.. _reasoning-models:

Reasoning Models
----------------

Reasoning models think before they answer. ``reasoning_effort`` sets how much,
and ``"none"`` turns the thinking off on most of them:

.. code-block:: python

   from saia_python import reasoning_of, text_of

   response = client.chat.completions.create(
       model="qwen3.8-27b",
       messages=[{"role": "user", "content": "What is 17 + 25?"}],
       reasoning_effort="low",
   )
   print(reasoning_of(response))  # what the model thought
   print(text_of(response))       # the answer

:func:`~saia_python.reasoning_of` works on every route and returns ``""`` when
there was no thinking. It reads complete answers, not streams.

The library sends the field as it is, with the async client and
``completions_structured`` too. SAIA knows the levels ``none``, ``minimal``,
``low``, ``medium``, ``high``, ``xhigh`` and ``max``, but some models take only a
part of them. Any other level raises an :class:`~saia_python.APIError` whose
message names the accepted ones, though not always ``none``.

Seen 2027-01-01, with three short questions per model and level:

.. list-table::
   :header-rows: 1
   :widths: 36 30 34

   * - Model
     - Accepted levels
     - Thinking
   * - ``deepseek-v4-flash-0731``, ``qwen3.5-397b-a17b``, ``qwen3.6-35b-a3b``
     - all
     - off with ``none``
   * - ``deepseek-v4.1-flash-1017``
     - ``none``, ``low``, ``high``, ``xhigh``, ``max``
     - off with ``none``
   * - ``qwen3.8-27b``
     - ``none``, ``low``, ``medium``, ``xhigh`` (default)
     - off with ``none``
   * - ``gemma-4-31b-it``
     - all
     - off by default and with ``none``, on with any other level
   * - ``mistral-large-4-1t-a52b``
     - ``low``, ``medium``, ``high``
     - always on
   * - ``glm-5.3``, ``glm-5.3-flash``
     - all
     - on even with ``none``; short or skipped with ``low`` and ``high``
   * - ``eurollm-22b-instruct-2512``, ``meta-llama-3.1-8b-instruct``,
       ``qwen3-30b-a3b-instruct-2507``, ``qwen3-coder-next``,
       ``qwen3-omni-30b-a3b-instruct``
     - all
     - never; the level has no visible effect

What to know:

- **A level is a hint.** Apart from what the table says, the levels made no clear
  difference to the length of the thinking in these short questions.
- **Thinking counts against** ``max_tokens``. If the budget runs out first, the
  answer has the ``finish_reason`` ``"length"`` and may hold no text and no tool
  call. For a model that thinks,
  ``response["usage"]["completion_tokens_details"]["reasoning_tokens"]`` says how
  many tokens that took.
- **No small default without** ``max_tokens``. Asked for a long answer, 13 of the
  14 models were still generating after 45 seconds and more than 1,500 chunks;
  the other one finished by itself.
- **More than the context length is rejected.** ``max_tokens`` can be at most
  32,768 for ``eurollm-22b-instruct-2512`` and 25,536 for
  ``qwen3-omni-30b-a3b-instruct``. The other 12 models accepted 64,000.


Structured Output
-----------------

Pass a Pydantic v2 model and get a validated instance back. SAIA enforces the
model's JSON Schema on the server — the inference backend only lets the model
write tokens that fit the schema — so the answer parses without a retry loop:

.. code-block:: python

   from typing import Literal

   from pydantic import BaseModel

   class Sentiment(BaseModel):
       label: Literal["positive", "negative", "neutral"]
       confidence: float

   result = client.chat.completions_structured(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[{"role": "user", "content": "Sentiment of: 'The update broke my build.'"}],
       response_model=Sentiment,
   )
   print(result.label)  # negative

The schema shapes the answer but is not added to the prompt, so still say in
the messages what each field should hold.

Reasoning models think before they answer, and the thinking counts against
``max_tokens``. If the budget runs out first, the call raises
:class:`~saia_python.StructuredOutputError` instead of returning half an
object. Leave room, or turn thinking off: with ``reasoning_effort="none"`` where
the model takes it (see :ref:`reasoning-models`), or through the chat template:

.. code-block:: python

   from saia_python import StructuredOutputError

   try:
       result = client.chat.completions_structured(
           model="qwen3.6-35b-a3b",
           messages=[...],
           response_model=Sentiment,
           chat_template_kwargs={"enable_thinking": False},  # Qwen templates
       )
   except StructuredOutputError as err:
       print(err)                     # why the answer is unusable
       print(err.finish_reason)       # "length" when the budget ran out
       print(err.response["usage"])   # the tokens were still spent

``completions_structured`` returns only the instance. To keep the raw response
too (e.g. its ``usage``), use the two helpers it is built from:

.. code-block:: python

   from saia_python import parse_structured, response_format_for

   response = client.chat.completions.create(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[...],
       response_format=response_format_for(Sentiment),
   )
   result = parse_structured(response, Sentiment)
   print(response["usage"]["total_tokens"])

The async client has the same method (``await
client.chat.completions_structured(...)``), and the OpenAI SDK route works too:
``client.openai.chat.completions.parse(..., response_format=Sentiment)``.


Completions, Responses and Messages
-----------------------------------

Besides chat, SAIA answers on three more routes that generate text. Each native
call is named as in the vendor SDK, returns a dict like chat does, and has an
async twin on ``AsyncSAIAClient``:

.. code-block:: python

   from saia_python import iter_text, text_of, usage_of

   model = "qwen3-30b-a3b-instruct-2507"

   # /completions: the model continues the prompt verbatim, without a chat
   # template. Set max_tokens; without it SAIA stops after 16 tokens.
   completion = client.completions.create(model, "Once upon a time", max_tokens=64)

   # /responses: OpenAI's Responses format. It keeps no state, so send the
   # whole conversation as an input list.
   response = client.responses.create(
       model,
       [{"role": "user", "content": "Name a colour."}],
       instructions="Answer in one word.",
       max_output_tokens=16,
   )

   # /messages: Anthropic's Messages format; max_tokens is required.
   message = client.messages.create(
       model,
       [{"role": "user", "content": "Name a colour."}],
       max_tokens=256,
       system="Answer in one word.",
   )

   for result in (completion, response, message):
       print(text_of(result), usage_of(result))

   # iter_text yields the text of any route's stream and keeps the counts.
   text = iter_text(client.messages.create(
       model, [{"role": "user", "content": "Name three colours."}], max_tokens=64, stream=True,
   ))
   for piece in text:
       print(piece, end="")
   print(text.usage)

The first two routes also work through the OpenAI SDK, as
``client.openai.completions.create(...)`` and
``client.openai.responses.create(...)``, and ``text_of`` reads those results
too. As of 2026-11-22, GWDG's documentation lists neither ``/responses`` nor
``/messages``; both work (checked live that day). :doc:`implementation` lists
what works on each route and what the stateless ``/responses`` cannot do.


OpenAI SDK Integration
----------------------

The library provides an OpenAI-compatible client for use with tools that
require the ``openai`` SDK (RAGAS, LangChain, instructor, etc.).
Requires ``pip install saia-python[openai]``.

.. code-block:: python

   from saia_python import create_openai_client

   # Credentials resolved automatically (same as SAIAClient)
   openai_client = create_openai_client()

   # Chat completions via OpenAI SDK
   response = openai_client.chat.completions.create(
       model="deepseek-v4-flash-0731",
       messages=[{"role": "user", "content": "Hello!"}],
   )

   # Embeddings
   embedding = openai_client.embeddings.create(
       model="e5-mistral-7b-instruct",
       input="Text to embed",
   )

Or via the ``SAIAClient`` property:

.. code-block:: python

   client = SAIAClient()
   client.openai.chat.completions.create(model="...", messages=[...])

Integration with ecosystem tools:

.. code-block:: python

   # instructor
   import instructor
   patched = instructor.from_openai(create_openai_client())

   # RAGAS
   from ragas.llms import LangchainLLMWrapper
   from langchain_openai import ChatOpenAI

   llm = ChatOpenAI(
       model="deepseek-v4-flash-0731",
       openai_api_key=client._api_key,
       openai_api_base=client._base_url,
   )


Tokenizers
----------

Download the open-weight models' tokenizers and measure prompts offline — token
counts, the special/structural-token overhead a chat template adds, and subword
fertility. Requires ``pip install saia-python[tokenizer]``. Tokenizer files
(never the weights) are cached under ``~/saia_python/tokenizers/``.

.. code-block:: python

   from saia_python import chat_template_tokens, token_distribution

   # How many tokens does a system prompt cost on Gemma 4?
   r = chat_template_tokens(
       "gemma-4-31b-it",
       system="You are a careful assistant.",
       user="Summarise the attached report.",
   )
   print(r.num_tokens, "tokens;", r.overhead_tokens, "from special tokens")
   print(f"overhead is {r.overhead_ratio_total:.0%} of the templated total")
   print("subword fertility:", round(r.fertility, 3))

   # The system prompt may also be read from a .txt / .md file:
   r = chat_template_tokens("gemma-4-31b-it", system_file="system_prompt.md")

   # Size a RAG corpus against the embedding model ARCANA uses internally:
   dist = token_distribution("path/to/markdown", "qwen3-embedding-4b")
   print(dist.summary())

See :doc:`api/tokenizer` for the full surface (downloading, loading,
``client.tokenizers``, and the ``tiktoken`` path for the external OpenAI models).


Functional Interface
--------------------

All services are accessible as standalone functions. The API key is resolved
automatically when omitted:

.. code-block:: python

   from saia_python import list_model_ids, chat_completion, get_rate_limits

   list_model_ids()

   chat_completion(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[{"role": "user", "content": "Hello!"}],
   )

   print(get_rate_limits())
