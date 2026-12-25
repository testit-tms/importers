"""Retry transient TMS network failures (same policy as Java adapters)."""
import logging
import ssl
import time
from urllib.error import HTTPError as UrlHTTPError

import urllib3.exceptions

MAX_ATTEMPTS = 15
BACKOFF_MS = (1000, 2000) + (4000,) * 13
# urllib3 HTTPError is a transport failure, not an HTTP status.
_TRANSIENT = (OSError, ssl.SSLError, urllib3.exceptions.HTTPError)


def rewind_files(files):
    """Reset upload streams so a retry can read attachment bytes again."""
    if not files:
        return
    for value in files.values():
        items = value if isinstance(value, (list, tuple)) else (value,)
        for item in items:
            seek = getattr(item, "seek", None)
            if seek is None:
                continue
            try:
                seek(0)
            except Exception:
                pass


def _walk(error):
    # type: (BaseException) -> object
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _is_http_error(error):
    # type: (BaseException) -> bool
    status = getattr(error, "status", None)
    return isinstance(status, int) and status >= 100


def _is_ssl_wrap(error):
    # type: (BaseException) -> bool
    reason = str(getattr(error, "reason", "") or "")
    return getattr(error, "status", None) == 0 and "SSLError" in reason


def is_transient(error):
    # type: (BaseException) -> bool
    if _is_http_error(error):
        return False
    for current in _walk(error):
        if isinstance(current, UrlHTTPError) or _is_http_error(current):
            return False
        if isinstance(current, _TRANSIENT) or _is_ssl_wrap(current):
            return True
    return False


def with_http_retries(fn, max_attempts=MAX_ATTEMPTS, label="Request"):
    """Run fn up to max_attempts times on transient network errors."""
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:
            last = attempt == max_attempts
            if _is_http_error(exc) or not is_transient(exc) or last:
                raise
            delay_ms = BACKOFF_MS[min(attempt - 1, len(BACKOFF_MS) - 1)]
            logging.warning(
                "TMS %s failed (attempt %s/%s): %s: %s; retry in %sms",
                label, attempt, max_attempts,
                type(exc).__name__, exc, delay_ms,
            )
            time.sleep(delay_ms / 1000.0)
    raise RuntimeError("unreachable")


class RetryingApiClientMixin:
    """Wrap generated call_api so every adapters request retries."""

    def call_api(self, resource_path, method, *args, **kwargs):
        parent = super().call_api
        if kwargs.get("async_req"):
            return parent(resource_path, method, *args, **kwargs)

        def once():
            rewind_files(kwargs.get("files"))
            return parent(resource_path, method, *args, **kwargs)

        return with_http_retries(
            once, label="%s %s" % (method, resource_path))
