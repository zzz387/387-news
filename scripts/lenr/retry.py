"""Bounded retry policy shared by transport and Pages verification."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import random
import socket
import ssl
import time
from urllib.error import HTTPError, URLError

TRANSIENT = {408, 429, 500, 502, 503, 504}


def retry_after(value):
    try:
        if value.isdigit():
            return int(value)
        return max(0, (parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds())
    except (AttributeError, ValueError, TypeError, OverflowError):
        return 0


def delay(attempt, minimum=0):
    return max(minimum, 2**attempt + random.uniform(0, 0.8))


def temporary(error):
    if isinstance(error, HTTPError):
        return error.code in TRANSIENT
    reason = error.reason if isinstance(error, URLError) else error
    return isinstance(reason, (TimeoutError, ConnectionError, socket.gaierror, ssl.SSLError))


def web(fetch, url, attempts=4):
    for attempt in range(attempts):
        try:
            return fetch(url)
        except (OSError, URLError) as exc:
            header = exc.headers.get('Retry-After','') if isinstance(exc, HTTPError) and exc.headers else ''
            wait = delay(attempt, retry_after(header))
            if not temporary(exc) or attempt+1 == attempts or wait > 30:
                raise
            time.sleep(wait)

