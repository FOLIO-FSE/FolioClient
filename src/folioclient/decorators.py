"""This module contains decorators for the FolioClient package."""

import inspect
import logging
import os
import threading
from functools import wraps
from http import HTTPStatus
from typing import Awaitable, Callable, ParamSpec, TypeVar, overload

import httpx
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    before_sleep_log,
    after_log,
    RetryCallState,
)

from folioclient.exceptions import FolioClientClosed

P = ParamSpec("P")
T = TypeVar("T")

logger = logging.getLogger(__name__)

# Clients replaced after a dropped connection; closed when the FolioClient is closed.
RETIRED_CLIENTS = "_retired_http_clients"


# Retry condition functions
def should_retry_server_error(exception: Exception) -> bool:
    """Check if exception is a retryable server error."""
    if isinstance(exception, httpx.ConnectError):
        return True
    if isinstance(exception, httpx.HTTPStatusError):
        return exception.response.status_code in [502, 503, 504]
    return False


def should_retry_auth_error(exc):
    """
    Determine if a request should be retried. If the exception
    is an HTTPStatusError with a status code of 403,
    the function returns true.

    parameters:
        exc: The exception raised by the request

    returns:
        True if the request should be retried, False otherwise
    """
    return exc.response.status_code == HTTPStatus.FORBIDDEN if hasattr(exc, "response") else False


# Custom retry condition classes for tenacity
class ServerErrorRetryCondition:
    """Custom retry condition for server errors."""

    def __call__(self, retry_state):
        """Check if we should retry based on server error conditions."""
        if not retry_state.outcome.failed:
            return False
        exception = retry_state.outcome.exception()
        return should_retry_server_error(exception)


class AuthErrorRetryCondition:
    """Custom retry condition for auth errors."""

    def __call__(self, retry_state):
        """Check if we should retry based on auth error conditions."""
        if not retry_state.outcome.failed:
            return False
        exception = retry_state.outcome.exception()
        return should_retry_auth_error(exception)


def auth_refresh_callback(retry_state: RetryCallState) -> None:
    """
    Auth refresh callback for FolioClient instance methods.

    Since these decorators are only used on FolioClient instance methods,
    the first argument (self) is always the FolioClient instance.
    """
    if retry_state.attempt_number > 1:
        # For instance methods, the first argument is always 'self'
        if retry_state.args and hasattr(retry_state.args[0], "login"):
            folio_client = retry_state.args[0]
            logger.info("Refreshing FOLIO authentication before retry")
            folio_client.login()


# Configuration getters (keeping compatibility with existing env vars)
def get_server_retry_config() -> dict:
    """Get server retry configuration from environment."""
    # Support both capped and uncapped max wait behavior
    max_wait_env = os.environ.get("FOLIOCLIENT_SERVER_ERROR_MAX_WAIT")
    if max_wait_env is None:
        # Default to FOLIO-experienced behavior: no cap (like original implementation)
        max_wait = float("inf")
    elif max_wait_env.lower() in ("unlimited", "inf", "none"):
        # Explicit unlimited setting
        max_wait = float("inf")
    else:
        # Use specified maximum
        max_wait = float(max_wait_env)

    # Convert max_retries to attempts (add 1 for initial attempt)
    max_retries = int(
        os.environ.get("FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES", "")
        or os.environ.get("SERVER_ERROR_RETRIES_MAX", "0")
    )
    max_attempts = max_retries + 1  # Convert retries to total attempts

    return {
        "stop": stop_after_attempt(max_attempts),
        "wait": wait_exponential(
            multiplier=float(
                os.environ.get("FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY", "")
                or os.environ.get("SERVER_ERROR_RETRY_DELAY", "10.0")
            ),
            max=max_wait,  # Now configurable: unlimited by default, or specify a cap
            exp_base=float(
                os.environ.get("FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR", "")
                or os.environ.get("SERVER_ERROR_RETRY_FACTOR", "3.0")
            ),
        ),
        "retry": ServerErrorRetryCondition(),
        "before_sleep": before_sleep_log(logger, logging.INFO),
        "after": after_log(logger, logging.DEBUG),
        "reraise": True,
    }


def get_auth_retry_config() -> dict:
    """Get auth retry configuration from environment."""
    # Support both capped and uncapped max wait behavior for auth retries too
    auth_max_wait_env = os.environ.get("FOLIOCLIENT_AUTH_ERROR_MAX_WAIT")
    if auth_max_wait_env is None:
        # Default: reasonable cap for auth errors (they should be faster to resolve)
        auth_max_wait = 60.0
    elif auth_max_wait_env.lower() in ("unlimited", "inf", "none"):
        # Explicit unlimited setting
        auth_max_wait = float("inf")
    else:
        # Use specified maximum
        auth_max_wait = float(auth_max_wait_env)

    # Convert max_retries to attempts (add 1 for initial attempt)
    max_retries = int(
        os.environ.get("FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES", "")
        or os.environ.get("AUTH_ERROR_RETRIES_MAX", "0")
    )
    max_attempts = max_retries + 1  # Convert retries to total attempts

    return {
        "stop": stop_after_attempt(max_attempts),
        "wait": wait_exponential(
            multiplier=float(
                os.environ.get("FOLIOCLIENT_AUTH_ERROR_RETRY_DELAY", "")
                or os.environ.get("AUTH_ERROR_RETRY_DELAY", "10.0")
            ),
            max=auth_max_wait,  # Configurable: 60s default, or specify cap/unlimited
            exp_base=float(
                os.environ.get("FOLIOCLIENT_AUTH_ERROR_RETRY_FACTOR", "")
                or os.environ.get("AUTH_ERROR_RETRY_FACTOR", "3.0")
            ),
        ),
        "retry": AuthErrorRetryCondition(),
        "before_sleep": auth_refresh_callback,
        "after": after_log(logger, logging.DEBUG),
        "reraise": True,
    }


# Modern retry decorators
@overload
def folio_retry_on_server_error(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def folio_retry_on_server_error(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def folio_retry_on_server_error(func: Callable) -> Callable:
    """
    Modern retry decorator for server errors using tenacity.

    - Single decorator that works for both sync and async
    - Configuration through environment variables
    - Built-in exponential backoff with optional jitter
    - Comprehensive logging

    Environment Variables:
        FOLIOCLIENT_MAX_SERVER_ERROR_RETRIES: Max attempts (default: 0 - no retries)
        SERVER_ERROR_RETRIES_MAX: Legacy fallback (default: 0 - no retries)
        FOLIOCLIENT_SERVER_ERROR_RETRY_DELAY: Initial delay (default: 10.0)
        SERVER_ERROR_RETRY_DELAY: Legacy fallback (default: 10.0)
        FOLIOCLIENT_SERVER_ERROR_MAX_WAIT: Max wait time (default: unlimited)
            - Set to a number (e.g., "60") for a cap in seconds
            - Set to "unlimited", "inf", or "none" for no cap
            - Unset (default) = unlimited (matches original behavior)
        FOLIOCLIENT_SERVER_ERROR_RETRY_FACTOR: Backoff factor (default: 3.0)
        SERVER_ERROR_RETRY_FACTOR: Legacy fallback (default: 3.0)
    """
    return retry(**get_server_retry_config())(func)


@overload
def folio_retry_on_auth_error(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def folio_retry_on_auth_error(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def folio_retry_on_auth_error(func: Callable) -> Callable:
    """
    Modern retry decorator for auth errors using tenacity.

    - Single decorator that works for both sync and async
    - Automatic authentication refresh before retries
    - Configuration through environment variables
    - Built-in exponential backoff with optional jitter

    Environment Variables:
        FOLIOCLIENT_MAX_AUTH_ERROR_RETRIES: Max attempts (default: 0 - no retries)
        AUTH_ERROR_RETRIES_MAX: Legacy fallback (default: 0 - no retries)
        FOLIOCLIENT_AUTH_ERROR_RETRY_DELAY: Initial delay (default: 10.0)
        AUTH_ERROR_RETRY_DELAY: Legacy fallback (default: 10.0)
        FOLIOCLIENT_AUTH_ERROR_MAX_WAIT: Max wait time (default: 60.0)
            - Set to a number (e.g., "30") for a cap in seconds
            - Set to "unlimited", "inf", or "none" for no cap
            - Default: 60 seconds (auth issues should resolve quickly)
        FOLIOCLIENT_AUTH_ERROR_RETRY_FACTOR: Backoff factor (default: 3.0)
        AUTH_ERROR_RETRY_FACTOR: Legacy fallback (default: 3.0)
    """
    return retry(**get_auth_retry_config())(func)


# Combined decorator for convenience
@overload
def folio_retry_all_errors(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def folio_retry_all_errors(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def folio_retry_all_errors(func: Callable) -> Callable:
    """
    Convenience decorator that combines both server and auth error retries.

    This applies both retry strategies, with auth retries happening first
    (inner decorator) and server retries happening second (outer decorator).
    """
    # Apply auth retry first, then server retry
    return folio_retry_on_server_error(folio_retry_on_auth_error(func))


@overload
def handle_remote_protocol_error(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def handle_remote_protocol_error(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def handle_remote_protocol_error(func):
    """
    Decorator to recover from a dropped connection (``httpx.RemoteProtocolError``).

    A server or proxy may close a pooled keep-alive connection at the moment we send a
    request on it (RFC 9112, section 9.3), which surfaces as "Server disconnected without
    sending a response". The pool discards the broken connection, so the request is
    retried once, immediately, on the same client, which opens a new connection. If that
    also fails, the client is rebuilt (once, under a lock, and only if no other call has
    already replaced it) and the request is tried a last time.

    The failed client is not closed, because other threads or tasks may still be using it.
    It is closed when the FolioClient is closed. Works with sync and async methods.
    """
    if inspect.iscoroutinefunction(func) or inspect.isasyncgenfunction(func):
        return _recovering_async(func)
    return _recovering_sync(func)


def _recovering_sync(func):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        failed = _open_client(self, "httpx_client")
        try:
            return func(self, *args, **kwargs)
        except httpx.RemoteProtocolError:
            logging.warning("Caught httpx.RemoteProtocolError. Retrying on a new connection.")
        try:
            return func(self, *args, **kwargs)
        except httpx.RemoteProtocolError:
            if _rebuild_sync(self, failed):
                logging.warning("httpx.RemoteProtocolError again. Recreated httpx.Client.")
            return func(self, *args, **kwargs)

    return wrapper


def _recovering_async(func):
    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        failed = _open_client(self, "async_httpx_client")
        try:
            return await func(self, *args, **kwargs)
        except httpx.RemoteProtocolError:
            logging.warning("Caught httpx.RemoteProtocolError. Retrying on a new connection.")
        try:
            return await func(self, *args, **kwargs)
        except httpx.RemoteProtocolError:
            if _rebuild_async(self, failed):
                logging.warning("httpx.RemoteProtocolError again. Recreated httpx.AsyncClient.")
            return await func(self, *args, **kwargs)

    return wrapper


def _open_client(owner, attr: str):
    """The persistent client in use when a call starts, or None (a temporary one is used)."""
    client = getattr(owner, attr, None)
    return client if client is not None and not client.is_closed else None


def _swap_client(owner, attr: str, failed, new_client) -> bool:
    """Replace ``failed`` with ``new_client`` unless another call already did."""
    if failed is None or getattr(owner, attr, None) is not failed:
        return False
    setattr(owner, attr, new_client)
    owner.__dict__.setdefault(RETIRED_CLIENTS, []).append(failed)
    return True


def _rebuild_sync(owner, failed) -> bool:
    lock = owner.__dict__.setdefault("_http_client_lock", threading.Lock())
    with lock:
        if failed is None or getattr(owner, "httpx_client", None) is not failed:
            return False
        return _swap_client(owner, "httpx_client", failed, owner.get_folio_http_client())


def _rebuild_async(owner, failed) -> bool:
    # No lock needed: there is no await between the identity check and the swap, so no
    # other task on this event loop can interleave.
    if failed is None or getattr(owner, "async_httpx_client", None) is not failed:
        return False
    return _swap_client(owner, "async_httpx_client", failed, owner.get_folio_http_client_async())


def use_client_session_with_generator(func):
    """
    Decorator to use or create an httpx.Client session for the FolioClient
    if one is not already created or the existing httpx.Client is closed

    This decorator assumes it is decorating an instance method on a FolioClient object
    """

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        needs_temp_client = (
            not hasattr(self, "httpx_client")
            or not self.httpx_client
            or self.httpx_client.is_closed
        )
        if needs_temp_client:
            with self.get_folio_http_client() as httpx_client:
                self.httpx_client = httpx_client
                yield from func(self, *args, **kwargs)
        elif not self.is_closed:
            yield from func(self, *args, **kwargs)
        else:
            raise FolioClientClosed()

    @wraps(func)
    async def async_wrapper(self, *args, **kwargs):
        needs_temp_client = (
            not hasattr(self, "async_httpx_client")
            or not self.async_httpx_client
            or self.async_httpx_client.is_closed
        )
        if needs_temp_client:
            async with self.get_folio_http_client_async() as async_httpx_client:
                self.async_httpx_client = async_httpx_client
                async for item in func(self, *args, **kwargs):
                    yield item
        elif not self.is_closed:
            async for item in func(self, *args, **kwargs):
                yield item
        else:
            raise FolioClientClosed()

    if inspect.iscoroutinefunction(func) or inspect.isasyncgenfunction(func):
        return async_wrapper
    else:
        return wrapper


@overload
def use_client_session(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def use_client_session(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def use_client_session(func):
    """
    Decorator to use or create an httpx.Client session for the FolioClient
    if one is not already created or the existing httpx.Client is closed
    """

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        needs_temp_client = (
            not hasattr(self, "httpx_client")
            or not self.httpx_client
            or self.httpx_client.is_closed
        )
        if needs_temp_client:
            with self.get_folio_http_client() as httpx_client:
                self.httpx_client = httpx_client
                return func(self, *args, **kwargs)
        elif not self.is_closed:
            return func(self, *args, **kwargs)
        else:
            raise FolioClientClosed()

    @wraps(func)
    async def async_wrapper(self, *args, **kwargs):
        needs_temp_client = (
            not hasattr(self, "async_httpx_client")
            or not self.async_httpx_client
            or self.async_httpx_client.is_closed
        )
        if needs_temp_client:
            async with self.get_folio_http_client_async() as async_httpx_client:
                self.async_httpx_client = async_httpx_client
                return await func(self, *args, **kwargs)
        elif not self.is_closed:
            return await func(self, *args, **kwargs)
        else:
            raise FolioClientClosed()

    if inspect.iscoroutinefunction(func) or inspect.isasyncgenfunction(func):
        return async_wrapper
    else:
        return wrapper
