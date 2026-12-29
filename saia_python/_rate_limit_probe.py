"""The ``get_rate_limits()`` probe without its I/O, for both clients.

SAIA sends rate-limit headers only for a request that names a model it serves.
The probe is therefore a ``POST /chat/completions`` whose body holds nothing but
``model``: SAIA rejects it with HTTP 400 before anything is generated, and the
response still carries the headers.

:class:`RateLimitProbe` holds every decision around that request: which model
to name, what to send, and how to read the answer. The clients
(:class:`~saia_python.SAIAClient`, :class:`~saia_python.aio.AsyncSAIAClient`)
only fetch the model listing and send the request.
"""

from __future__ import annotations

import logging
from typing import Any

from .exceptions import raise_for_status
from .models import probe_model_id
from .rate_limits import RateLimitInfo, parse_rate_limits


class RateLimitProbe:
    """The decisions of one client's ``get_rate_limits()``.

    Args:
        base_url: The SAIA API base URL.
        log: The client module's logger, so the warnings keep its name.

    Attributes:
        url: Where the probe is posted.
        picked: The model picked from ``GET /models``, kept for the next call;
            ``None`` until one is picked, and again once it stops working.
    """

    def __init__(self, base_url: str, log: logging.Logger):
        self.url = f"{base_url}/chat/completions"
        self.picked: str | None = None
        self._log = log

    def needs_models(self, model: str | None) -> bool:
        """Whether the caller has to fetch the model listing for :meth:`pick`."""
        return model is None and self.picked is None

    def pick(self, models: list) -> None:
        """Pick the probe model from a ``GET /models`` listing and keep it."""
        self.picked = probe_model_id(models)

    def body(self, model: str | None) -> dict | None:
        """Return the probe's JSON body: the caller's ``model``, else the picked one.

        ``None`` when there is no model to name; a warning says so, and the
        caller returns empty limits without sending anything.
        """
        chosen = model if model is not None else self.picked
        if chosen is None:
            self._log.warning(
                "get_rate_limits: GET /models listed no model to probe with"
            )
            return None
        return {"model": chosen}

    def read(self, resp: Any, body: dict, *, picked: bool) -> RateLimitInfo:
        """Read the rate limits off the probe's response.

        The probe is *expected* to fail with HTTP 400 (it has no messages) and
        still carries the headers, so only a 401/403 raises: the key is bad.
        A response without the headers gives empty limits and a warning. If
        the model was picked here (``picked``) it may have been retired, so it
        is dropped and the next call picks again.

        Raises:
            AuthenticationError: On HTTP 401/403.
        """
        if resp.status_code in (401, 403):
            raise_for_status(resp)
        info = parse_rate_limits(resp.headers)
        if info == RateLimitInfo():
            if picked:
                self.picked = None
            self._log.warning(
                "get_rate_limits: the probe (HTTP %s, model %r) carried no "
                "rate-limit headers",
                resp.status_code,
                body["model"],
            )
        return info
