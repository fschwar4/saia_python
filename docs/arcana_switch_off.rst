ARCANA switch-off in 2027
=======================================================================

.. warning::

   GWDG switches the ARCANA API off in the **second quarter of 2027**. Existing
   collections are not migrated automatically.

GWDG announces this on its pages
`Arcana API (previous REST interface) <https://docs.ai.gwdg.de/en/services/saia/technical/arcana-api/index.html>`_
and
`Migration Guide <https://docs.ai.gwdg.de/en/user/ai-services/arcana/migration-guide/index.html>`_
(read 2026-12-29). No exact day is given there.


What stops working
-----------------------------------------------------------------------

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - In saia-python
     - Why
   * - ``client.arcana`` and ``saia_python.arcana``, sync and async
     - uses the routes under ``/v1/arcanas/api/v1``
   * - ``client.arcana.chat()``, ``arcana_chat()``, ``apply_arcana_fields()``
     - use the ``arcana`` field in ``/v1/chat/completions``
   * - ``client.arcana_version()``, ``client.arcana_heartbeat()``
     - use the same routes
   * - ``client.health_check()``
     - also asks for the ARCANA heartbeat, so it reports ``False`` once that is
       gone; ``health_check(verbose=True)["models_ok"]`` shows the chat side alone

Everything else, such as chat, completions, documents, voice and models, does not
use these routes.


The warning
-----------------------------------------------------------------------

Using any of these emits a :class:`FutureWarning`, which Python shows once per
calling line. It is not raised when you pass ``arcana=`` to
``client.chat.completions.create()`` yourself, although that field ends as well.

To silence it once you have a plan:

.. code-block:: python

   import warnings

   warnings.filterwarnings(
       "ignore", message="GWDG switches off the ARCANA API", category=FutureWarning
   )


What to do
-----------------------------------------------------------------------

- **Keep your original files.** Collections have to be created anew in the
  successor, GWDG's ``saia-rag`` service, and the files uploaded again. GWDG
  recommends the originals over the Markdown the old system made from them.
- **Switch before the second quarter of 2027.** Until then both systems run side
  by side. The migration guide describes the steps in the web interface.
- **From code, the successor is not reachable with an API key.** GWDG offers
  ``saia-rag`` through MCP (the Model Context Protocol), but the public API does
  not expose that path: ``/v1/mcp/saia-rag/mcp`` answered HTTP 400
  ``Service or model not specified`` with a valid key (seen 2026-12-29). GWDG's
  `MCP services <https://docs.ai.gwdg.de/en/services/saia/technical/mcp-services/index.html>`_
  page reports the same for 27 November 2026.
