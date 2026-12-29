SAIA Python Wrapper
===================

A Python wrapper for the `GWDG SAIA platform <https://docs.ai.gwdg.de/en/services/saia/index.html>`_ REST API,
providing object-oriented and functional interfaces to Chat AI and SAIA's other
text-generation routes, Voice AI, ARCANA (RAG), and document conversion services.

.. grid:: 2
   :gutter: 3

   .. grid-item-card:: Getting Started
      :link: quickstart
      :link-type: doc

      Installation, authentication, and initial API calls.

   .. grid-item-card:: Explanations
      :link: explanations
      :link-type: doc

      Architecture, implementation rationale, and configuration reference.

   .. grid-item-card:: API Reference
      :link: api/index
      :link-type: doc

      Complete reference for all classes and functions.

   .. grid-item-card:: Extensions
      :link: extensions
      :link-type: doc

      Higher-level recipes built on the wrapper — e.g. ARCANA incremental sync
      and tokenizers.

   .. grid-item-card:: Development
      :link: development
      :link-type: doc

      Local setup, testing, documentation builds, and release workflow.

   .. grid-item-card:: Architecture Decisions
      :link: adr/index
      :link-type: doc

      Records of significant design decisions (MADR format) and their rationale.


Wrapped Services
----------------

- `Chat AI <https://docs.ai.gwdg.de/en/services/chat-ai/index.html>`_ — chat completions with streaming, tool calling, public MCP servers, and structured output (Pydantic)
- `Completions <https://docs.ai.gwdg.de/en/services/saia/technical/api/basics/index.html>`_ — raw-text completion on ``/completions``: the model continues a prompt, without a chat template
- Responses API — OpenAI's Responses format on ``/responses``, stateless; not in GWDG's documentation (seen 2026-11-22), see :doc:`implementation`
- Messages API — Anthropic's Messages format on ``/messages``, without the Anthropic SDK; not in GWDG's documentation (seen 2026-11-22), see :doc:`implementation`
- `Voice AI <https://docs.ai.gwdg.de/en/services/voice-ai/index.html>`_ — audio transcription and translation (Whisper)
- `ARCANA <https://docs.ai.gwdg.de/en/services/saia/technical/arcana-api/index.html>`_ — RAG: knowledge base management and retrieval-augmented chat; **switched off by GWDG in the second quarter of 2027**, see :doc:`arcana_switch_off`
- `Documents (Docling) <https://docs.ai.gwdg.de/en/services/saia/technical/api/documents/index.html>`_ — PDF and document conversion to Markdown, HTML, JSON
- `Models <https://docs.ai.gwdg.de/en/services/saia/technical/api/basics/index.html>`_ — list available models and probe tool-calling support
- `Rate Limits <https://docs.ai.gwdg.de/en/services/saia/administration/rate-limits/index.html>`_ — inspect current quota and usage


Minimal example
---------------

.. code-block:: python

   from saia_python import SAIAClient

   client = SAIAClient()  # API key resolved from env var, .saia_api, or .env

   print(client.models.list_ids())

   response = client.chat.completions.create(
       model="qwen3-30b-a3b-instruct-2507",
       messages=[{"role": "user", "content": "Hello!"}],
   )
   print(response["choices"][0]["message"]["content"])
   print(client.get_rate_limits())

Institutions & Funding
----------------------
|

.. image:: _static/cidbn_logo.svg
   :alt: CIDBN Logo
   :height: 80px
   :target: https://uni-goettingen.de/de/608362.html

The developer team is part of the `Göttingen Campus Institute for Dynamics
of Biological Networks (CIDBN) <https://uni-goettingen.de/de/608362.html>`_.


.. toctree::
   :maxdepth: 2
   :hidden:

   quickstart
   explanations
   api/index
   extensions
   development
   adr/index
   CHANGELOG
