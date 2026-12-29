"""What the sync services share: their setup and the generation call.

The async services share the same through ``_AsyncService`` in
:mod:`saia_python.aio`. Both are one level deep on purpose: they hold what
would otherwise be retyped in every service, nothing else.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ._http import (
    GENERATION_TIMEOUT,
    RetryPolicy,
    Timeout,
    coerce_retry,
    post_generation,
    resolve_retry,
)
from ._streaming import SSEStream

if TYPE_CHECKING:
    import requests


class Service:
    """Base of the sync services that take a session, a base URL and a retry policy.

    Args:
        session: A :class:`requests.Session` with auth headers configured.
        base_url: The SAIA API base URL.
        retry: The service's rate-limit :class:`~saia_python.RetryPolicy`
            (``None`` gives the defaults, ``False`` disables retry).
    """

    def __init__(
        self,
        session: requests.Session,
        base_url: str,
        *,
        retry: RetryPolicy | bool | None = None,
    ):
        self._session = session
        self._base_url = base_url
        self._retry = coerce_retry(retry)

    def _generate(
        self,
        route: str,
        body: dict,
        *,
        stream: bool,
        retry: RetryPolicy | bool | None,
        headers: dict | None = None,
        timeout: Timeout = GENERATION_TIMEOUT,
    ) -> dict | SSEStream:
        """POST ``body`` to a generating ``route`` (e.g. ``"/completions"``).

        ``retry`` is the per-call override of the service's policy.
        """
        return post_generation(
            self._session,
            f"{self._base_url}{route}",
            body,
            headers=headers,
            stream=stream,
            policy=resolve_retry(self._retry, retry),
            timeout=timeout,
        )

    def __repr__(self) -> str:
        return f"{type(self).__name__}(base_url={self._base_url!r})"
