"""Retry policy and decorator for transient FOLIO/network failures.

Retrying is split by concern:

* ``FolioAuth`` (``_httpx.py``) owns 401 refresh and the 403 replay, because it can see
  and replay the request itself.
* ``handle_remote_protocol_error`` (``decorators.py``) owns stale keep-alive
  connections: one immediate retry on the same client (then a rebuilt one), regardless of
  policy; writes only with ``idempotent=True``.
* This module owns backoff retries of transient failures (connection problems,
  timeouts, 429/502/503/504). It is opt-in (``max_retries`` defaults to 0), with one
  exception: a response that carries ``Retry-After`` is the server asking for a retry, so
  a response that carries it is retried (``retry_after_retries``) even when ``max_retries`` is 0.
"""

from __future__ import annotations

import inspect
import logging
import math
import os
import random
import sys
import time
import warnings
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from functools import wraps
from typing import Any, Awaitable, Callable, Collection, ParamSpec, TypeVar, overload

import httpx2
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    Retrying,
    retry_if_exception,
    wait_exponential,
)

from folioclient.exceptions import (
    FolioNetworkError,
    FolioProtocolError,
    FolioSystemUnavailableError,
)

P = ParamSpec("P")
T = TypeVar("T")

logger = logging.getLogger(__name__)

TRANSIENT_STATUS_CODES = frozenset({429, 502, 503, 504})
# folio_errors translates httpx2 transport errors into FolioConnectionError subclasses that
# are NOT httpx2.NetworkError/RemoteProtocolError, and the retry decorator sits outside
# folio_errors, so both the raw and the translated forms must be recognized.
_TRANSIENT_ERRORS = (
    httpx2.NetworkError,
    httpx2.TimeoutException,
    httpx2.RemoteProtocolError,
    FolioSystemUnavailableError,
    FolioNetworkError,
    FolioProtocolError,
)
_UNLIMITED = {"unlimited", "inf", "none"}

# Error codes in the body of a module sidecar's 503 that mean it stopped the request at
# ingress (tenant entitlements or routes not loaded yet, mod-users-keycloak not resolved)
# and never forwarded it to the module. Unlike other 503s, repeating the request is safe even
# for a write. The sidecar's egress-401 503 (``authorization_error``) is deliberately absent:
# the module had already started handling the request by then.
_NOT_FORWARDED_CODES = frozenset(
    {
        "entitlements_not_loaded_error",
        "routes_not_initialized_error",
        "mod_users_keycloak_target_not_resolved_error",
    }
)

# Handled by FolioAuth (refresh and replay), so retrying them here would multiply attempts.
_AUTH_STATUS_CODES = frozenset({401, 403})

# Environment variables read by folioclient 1.x that 2.0 no longer honors.
_REMOVED_ENV_VARS = (
    # Auth-error retries: 401/403 handling now lives entirely in FolioAuth.
    "FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES",
    "FOLIOCLIENT_AUTH_ERROR_RETRY_DELAY",
    "FOLIOCLIENT_AUTH_ERROR_RETRY_FACTOR",
    "FOLIOCLIENT_AUTH_ERROR_MAX_WAIT",
    # Legacy un-prefixed names.
    "SERVER_ERROR_RETRIES_MAX",
    "SERVER_ERROR_RETRY_DELAY",
    "SERVER_ERROR_RETRY_FACTOR",
    "AUTH_ERROR_RETRIES_MAX",
    "AUTH_ERROR_RETRY_DELAY",
    "AUTH_ERROR_RETRY_FACTOR",
)
# 1.x un-prefixed server-error names and their 2.0 replacements.
_RENAMED_ENV_VARS = {
    "SERVER_ERROR_RETRIES_MAX": "FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES",
    "SERVER_ERROR_RETRY_DELAY": "FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY",
    "SERVER_ERROR_RETRY_FACTOR": "FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR",
}


def _warn_removed_env_vars() -> None:
    """Warn about retry environment variables that are set but no longer have any effect."""
    for name in _REMOVED_ENV_VARS:
        if name not in os.environ:
            continue
        if "AUTH_ERROR" in name:
            advice = (
                "Auth (401/403) retries are handled by FolioAuth and are no longer configurable."
            )
        elif name in _RENAMED_ENV_VARS:
            advice = f"Use {_RENAMED_ENV_VARS[name]} or a RetryPolicy instead."
        else:
            advice = "Use a RetryPolicy or the FOLIOCLIENT_*_SERVER_ERROR_* variables."
        warnings.warn(
            f"The {name} environment variable is no longer used as of folioclient 2.0. {advice}",
            DeprecationWarning,
            stacklevel=_stacklevel_outside_package(),
        )


def _stacklevel_outside_package() -> int:
    """``stacklevel`` that blames the first caller outside this package.

    Python's default filters show a DeprecationWarning only when it is attributed to
    ``__main__``, so it must point at the user's code, whether they called
    ``RetryPolicy.from_env()`` or ``FolioClient(...)``.
    """
    package = os.path.dirname(os.path.abspath(__file__))
    frame = sys._getframe(1)  # the function that is about to call warnings.warn
    level = 1
    while frame is not None and os.path.abspath(frame.f_code.co_filename).startswith(package):
        frame = frame.f_back
        level += 1
    return level


def is_transient(
    exc: BaseException, status_codes: Collection[int] = TRANSIENT_STATUS_CODES
) -> bool:
    """Return True if ``exc`` is a failure worth retrying with backoff.

    HTTP errors count only if their status is in ``status_codes``; connection problems and
    timeouts always count.
    """
    if isinstance(exc, httpx2.HTTPStatusError):
        return exc.response.status_code in status_codes
    return isinstance(exc, _TRANSIENT_ERRORS)


def _retry_after(exc: BaseException | None) -> float | None:
    """Seconds requested by a ``Retry-After`` header on ``exc``'s response, if any."""
    if not isinstance(exc, httpx2.HTTPStatusError):
        return None
    value = exc.response.headers.get("Retry-After")
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:  # "-0000" means UTC with no local offset information
            when = when.replace(tzinfo=timezone.utc)
        seconds = when.timestamp() - time.time()
    # "inf" and "nan" parse as floats but are not valid delays.
    return max(0.0, seconds) if math.isfinite(seconds) else None


def _not_forwarded(exc: BaseException | None) -> bool:
    """True if ``exc`` is a sidecar 503 saying the request never reached the module."""
    if not isinstance(exc, httpx2.HTTPStatusError) or exc.response.status_code != 503:
        return False
    try:
        return exc.response.json()["errors"][0]["code"] in _NOT_FORWARDED_CODES
    except (ValueError, KeyError, IndexError, TypeError, httpx2.ResponseNotRead):
        return False


def _check_count(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {value!r}")
    if value < 0:
        raise ValueError(f"{name} cannot be negative, got {value}")


def _check_valid_number(
    name: str, value: object, *, minimum: float = 0.0, allow_inf: bool = False
) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    if math.isnan(value) or (math.isinf(value) and not allow_inf):
        raise ValueError(f"{name} must be a finite number, got {value}")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum:g}, got {value}")


def _parse_max_wait(raw: str) -> float:
    return math.inf if raw.lower() in _UNLIMITED else float(raw)


def _env_status_codes(default: frozenset[int]) -> frozenset[int]:
    """``FOLIOCLIENT_RETRY_STATUS_CODES``: unset keeps the default, set but empty means none."""
    raw = os.environ.get("FOLIOCLIENT_RETRY_STATUS_CODES")
    if raw is None:
        return default
    try:
        return frozenset(int(c) for c in raw.split(",") if c.strip())
    except ValueError as e:
        raise ValueError(
            f"Invalid value for FOLIOCLIENT_RETRY_STATUS_CODES: {raw!r} "
            "(expected comma-separated integers)"
        ) from e


def _env(name: str, parse: Callable[[str], Any], default: Any) -> Any:
    """Parse environment variable ``name``, or return ``default`` if unset or empty."""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return parse(raw)
    except ValueError as e:
        raise ValueError(f"Invalid value for {name}: {raw!r}") from e


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential-backoff settings for transient failures.

    Attributes:
        max_retries: Retries after the first attempt. 0 disables retrying.
        initial_delay: Seconds to wait before the first retry.
        factor: Multiplier applied to the delay on each further retry.
        max_wait: Upper bound in seconds for a single wait, including a server's
            ``Retry-After`` (``inf`` for none).
        jitter: Each wait is lengthened by a random 0 to ``jitter`` fraction of itself, so
            clients that fail together do not retry together. 0 disables it.
        retry_after_retries: Retries allowed when the server itself asks for one by sending
            ``Retry-After`` with a retryable status (e.g. a 503 while a module sidecar starts up).
            Applies even when ``max_retries`` is 0; the larger of the two limits is used for
            such a response. 0 turns this off.
        status_codes: HTTP statuses worth retrying (default 429, 502, 503, 504). Connection
            errors and timeouts are retried regardless. An empty set retries only those.
            401 and 403 are not allowed: ``FolioAuth`` owns them.
    """

    max_retries: int = 0
    initial_delay: float = 5.0
    factor: float = 3.0
    max_wait: float = 300.0
    jitter: float = 0.25
    status_codes: frozenset[int] = TRANSIENT_STATUS_CODES
    retry_after_retries: int = 5

    def __post_init__(self) -> None:
        codes = frozenset(self.status_codes)
        if bad := sorted(c for c in codes if not isinstance(c, int) or not 100 <= c <= 599):
            raise ValueError(f"status_codes must be HTTP status codes (100-599), got {bad}")
        if auth := sorted(codes & _AUTH_STATUS_CODES):
            raise ValueError(
                f"status_codes cannot include {auth}: 401/403 are handled by FolioAuth"
            )
        _check_count("max_retries", self.max_retries)
        _check_count("retry_after_retries", self.retry_after_retries)
        _check_valid_number("initial_delay", self.initial_delay)
        _check_valid_number("max_wait", self.max_wait, allow_inf=True)
        _check_valid_number("jitter", self.jitter)
        _check_valid_number("factor", self.factor, minimum=1.0)
        object.__setattr__(self, "status_codes", codes)

    @classmethod
    def from_env(cls) -> "RetryPolicy":
        """Build a policy from the ``FOLIOCLIENT_*_SERVER_ERROR_*`` environment variables.

        Emits a DeprecationWarning for each retry variable from 1.x that is set but ignored.
        """
        _warn_removed_env_vars()
        return cls(
            max_retries=_env("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", int, 0),
            initial_delay=_env("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY", float, cls.initial_delay),
            factor=_env("FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR", float, cls.factor),
            max_wait=_env("FOLIOCLIENT_SERVER_ERROR_MAX_WAIT", _parse_max_wait, cls.max_wait),
            jitter=_env("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER", float, cls.jitter),
            status_codes=_env_status_codes(cls.status_codes),
            retry_after_retries=_env(
                "FOLIOCLIENT_RETRY_AFTER_RETRIES", int, cls.retry_after_retries
            ),
        )

    def _server_directed(self, exc: BaseException | None) -> bool:
        """True if ``exc`` is a retryable HTTP error whose response sent ``Retry-After``."""
        return (
            exc is not None
            and self.retry_after_retries > 0
            and is_transient(exc, self.status_codes)
            and (_retry_after(exc) is not None or _not_forwarded(exc))
        )

    def _unprocessed(self, exc: BaseException) -> bool:
        """True if ``exc`` proves the request was never handled, so even a write may repeat."""
        return (
            self.retry_after_retries > 0
            and is_transient(exc, self.status_codes)
            and _not_forwarded(exc)
        )

    def _stop(self, state: RetryCallState) -> bool:
        exc = state.outcome.exception() if state.outcome else None
        limit = self.max_retries
        if self._server_directed(exc):
            limit = max(limit, self.retry_after_retries)
        return state.attempt_number > limit

    def _wait(self, state: RetryCallState) -> float:
        delay = wait_exponential(
            multiplier=self.initial_delay, exp_base=self.factor, max=self.max_wait
        )(state)
        # Jitter, not security, so a non-cryptographic generator is fine.
        delay *= 1 + random.uniform(0, self.jitter)  # noqa: S311
        exc = state.outcome.exception() if state.outcome else None
        requested = _retry_after(exc)
        if requested is not None:
            delay = max(delay, requested)
        return min(delay, self.max_wait)

    def _kwargs(self, *, unprocessed_only: bool = False) -> dict[str, Any]:
        if unprocessed_only:
            return {
                "stop": lambda state: state.attempt_number > self.retry_after_retries,
                "wait": self._wait,
                "retry": retry_if_exception(self._unprocessed),
                "before_sleep": _log_retry,
                "reraise": True,
            }
        return {
            "stop": self._stop,
            "wait": self._wait,
            "retry": retry_if_exception(lambda exc: is_transient(exc, self.status_codes)),
            "before_sleep": _log_retry,
            "reraise": True,
        }


def _log_retry(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    logger.info(
        "Retrying %s in %.3gs (attempt %d) after %s: %s",
        getattr(state.fn, "__qualname__", state.fn),
        state.next_action.sleep if state.next_action else 0,
        state.attempt_number,
        type(exc).__name__,
        exc,
    )


def _policy_for(owner: object) -> RetryPolicy:
    policy = getattr(owner, "_retry_policy", None)
    return policy if isinstance(policy, RetryPolicy) else RetryPolicy.from_env()


def _with_retries(
    func: Callable,
    enabled: Callable[[dict[str, Any]], bool],
    *,
    unprocessed_otherwise: bool = False,
) -> Callable:
    """Wrap ``func`` so it is retried per ``self._retry_policy`` when ``enabled(kwargs)``.

    When not enabled and ``unprocessed_otherwise`` is set, only a failure that proves the
    request was never handled (see ``_NOT_FORWARDED_CODES``) is retried.
    """
    if inspect.iscoroutinefunction(func):

        @wraps(func)
        async def async_wrapper(self, *args, **kwargs):
            on = enabled(kwargs)
            if not on and not unprocessed_otherwise:
                return await func(self, *args, **kwargs)
            retrying = AsyncRetrying(**_policy_for(self)._kwargs(unprocessed_only=not on))
            return await retrying(func, self, *args, **kwargs)

        return async_wrapper

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        on = enabled(kwargs)
        if not on and not unprocessed_otherwise:
            return func(self, *args, **kwargs)
        retrying = Retrying(**_policy_for(self)._kwargs(unprocessed_only=not on))
        return retrying(func, self, *args, **kwargs)

    return wrapper


@overload
def retry_transient(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def retry_transient(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def retry_transient(func: Callable) -> Callable:
    """Retry an instance method on transient failures using ``self._retry_policy``.

    Works for sync and async methods. The policy is read when the method is *called*,
    so it can be set per ``FolioClient`` and environment variables are honored even
    when set after import. Without a ``_retry_policy`` attribute, ``RetryPolicy.from_env()``
    is used.
    """
    return _with_retries(func, lambda kwargs: True)


@overload
def retry_if_idempotent(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def retry_if_idempotent(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def retry_if_idempotent(func: Callable) -> Callable:
    """Like :func:`retry_transient`, but only for calls passed ``idempotent=True``.

    For methods that change state (POST, PUT, DELETE), where repeating a request that
    may already have been processed is not always safe. The caller opts in per call; the
    wrapped method must accept an ``idempotent`` keyword. Without the flag, a write is still
    retried when a module sidecar answers 503 to say it never forwarded the request.
    """
    return _with_retries(
        func, lambda kwargs: bool(kwargs.get("idempotent")), unprocessed_otherwise=True
    )
