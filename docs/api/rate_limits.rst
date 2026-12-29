Rate Limits
===========

``print(client.get_rate_limits())`` shows each window's quota::

    SAIA Rate Limits:
      10s     59 /   60  remaining  (1 used)  full quota back in 15s
      hour  1596 / 1600  remaining  (4 used)  full quota back in 1h 47m
      day   2495 / 2500  remaining  (5 used)  full quota back in 11h 47m

The time at the end is what SAIA sends as ``x-ratelimit-reset-requests-*``. It
says when the *whole* quota is back, not when the next window starts, so it can
be longer than the window itself (seen 2026-12-29):

- **10s and hour** slide. A request counts until its clock-aligned window ends
  and then fades out over the next one. The full quota is therefore back at the
  end of the *next* window: at 11:12 the hour shows 1h 47m, which is 13:00. Part
  of it is back sooner. The fading was measured on the 10-second window; the
  hour's reset time fits the same pattern.
- **day**: the full quota is back at midnight in German time.

On a 429, :attr:`~saia_python.RateLimitInfo.retry_after` says when the next
request is admitted. The automatic retry waits for that, not for the full quota.

.. autoclass:: saia_python.RateLimitInfo
   :members:
   :undoc-members:

.. autofunction:: saia_python.parse_rate_limits
