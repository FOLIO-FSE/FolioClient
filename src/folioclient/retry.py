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
import time
import warnings
from dataclasses import dataclass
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


def _warn_removed_env_vars() -> None:
    """Warn about retry environment variables that are set but no longer have any effect."""
    for name in _REMOVED_ENV_VARS:
        if name not in os.environ:
            continue
        if name.startswith("FOLIOCLIENT_") and "AUTH_ERROR" in name:
            advice = (
                "Auth (401/403) retries are handled by FolioAuth and are no longer "
                "configurable."
            )
        else:
            advice = "Use the FOLIOCLIENT_-prefixed server error variables or RetryPolicy."
        warnings.warn(
            f"The {name} environment variable is no longer used as of folioclient 2.0. {advice}",
            DeprecationWarning,
            stacklevel=3,
        )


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
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def _not_forwarded(exc: BaseException | None) -> bool:
    """True if ``exc`` is a sidecar 503 saying the request never reached the module."""
    if not isinstance(exc, httpx2.HTTPStatusError) or exc.response.status_code != 503:
        return False
    try:
        return exc.response.json()["errors"][0]["code"] in _NOT_FORWARDED_CODES
    except (ValueError, KeyError, IndexError, TypeError, httpx2.ResponseNotRead):
        return False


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
        if self.retry_after_retries < 0:
            raise ValueError("retry_after_retries cannot be negative")
        object.__setattr__(self, "status_codes", codes)

    @classmethod
    def from_env(cls) -> "RetryPolicy":
        """Build a policy from the ``FOLIOCLIENT_*_SERVER_ERROR_*`` environment variables.

        Emits a DeprecationWarning for each retry variable from 1.x that is set but ignored.
        """
        _warn_removed_env_vars()
        raw_max = os.environ.get("FOLIOCLIENT_SERVER_ERROR_MAX_WAIT")
        if raw_max is None:
            max_wait = cls.max_wait
        elif raw_max.lower() in _UNLIMITED:
            max_wait = math.inf
        else:
            max_wait = float(raw_max)
        raw_codes = os.environ.get("FOLIOCLIENT_RETRY_STATUS_CODES")
        status_codes = (
            cls.status_codes
            if raw_codes is None
            else frozenset(int(c) for c in raw_codes.split(",") if c.strip())
        )
        return cls(
            max_retries=int(os.environ.get("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES") or 0),
            initial_delay=float(
                os.environ.get("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY") or cls.initial_delay
            ),
            factor=float(os.environ.get("FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR") or cls.factor),
            max_wait=max_wait,
            jitter=float(os.environ.get("FOLIOCLIENT_SERVER_ERROR_RETRY_JITTER") or cls.jitter),
            status_codes=status_codes,
            retry_after_retries=int(
                os.environ.get("FOLIOCLIENT_RETRY_AFTER_RETRIES") or cls.retry_after_retries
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
