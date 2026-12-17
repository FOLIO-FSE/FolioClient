"""This module contains decorators for the FolioClient package."""

import inspect
import logging
import threading
from functools import wraps
from typing import Awaitable, Callable, ParamSpec, TypeVar, overload

import httpx2

from folioclient.exceptions import FolioClientClosed

P = ParamSpec("P")
T = TypeVar("T")

logger = logging.getLogger(__name__)

# Clients replaced after a dropped connection; closed when the FolioClient is closed.
RETIRED_CLIENTS = "_retired_http_clients"


@overload
def handle_remote_protocol_error(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def handle_remote_protocol_error(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def handle_remote_protocol_error(func):
    """
    Decorator to recover from a dropped connection (``httpx2.RemoteProtocolError``).

    A server or proxy may close a pooled keep-alive connection at the moment we send a
    request on it (RFC 9112, section 9.3), which surfaces as "Server disconnected without
    sending a response". The pool discards the broken connection, so the request is
    retried **once, immediately, on the same client**, which opens a new connection. If
    that also fails, the client is rebuilt (once, under a lock, and only if no other call
    has already replaced it) and the request is tried a last time.

    The failed client is not closed, because other threads or tasks may still be using it.
    It is closed when the FolioClient is closed.

    Methods that take an ``idempotent`` keyword (the writes) are replayed only when it is
    true: the server may already have processed the request. Independent of the backoff
    ``RetryPolicy`` (see folioclient.retry). Works with sync and async methods.
    """
    gated = _is_gated(func)
    if inspect.iscoroutinefunction(func) or inspect.isasyncgenfunction(func):
        return _recovering_async(func, gated)
    return _recovering_sync(func, gated)


def _recovering_sync(func, gated: bool):
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        failed = _open_client(self, "httpx_client")
        try:
            return func(self, *args, **kwargs)
        except httpx2.RemoteProtocolError:
            if not _may_replay(gated, kwargs):
                raise
            logger.warning("Caught httpx2.RemoteProtocolError. Retrying on a new connection.")
        try:
            return func(self, *args, **kwargs)
        except httpx2.RemoteProtocolError:
            if _rebuild_sync(self, failed):
                logger.warning("httpx2.RemoteProtocolError again. Recreated httpx2.Client.")
            return func(self, *args, **kwargs)

    return wrapper


def _recovering_async(func, gated: bool):
    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        failed = _open_client(self, "async_httpx_client")
        try:
            return await func(self, *args, **kwargs)
        except httpx2.RemoteProtocolError:
            if not _may_replay(gated, kwargs):
                raise
            logger.warning("Caught httpx2.RemoteProtocolError. Retrying on a new connection.")
        try:
            return await func(self, *args, **kwargs)
        except httpx2.RemoteProtocolError:
            if _rebuild_async(self, failed):
                logger.warning("httpx2.RemoteProtocolError again. Recreated httpx2.AsyncClient.")
            return await func(self, *args, **kwargs)

    return wrapper


def _is_gated(func) -> bool:
    """True if ``func`` takes an ``idempotent`` keyword, i.e. it is a write."""
    try:
        return "idempotent" in inspect.signature(func).parameters
    except (TypeError, ValueError):  # pragma: no cover - uninspectable callables
        return False


def _may_replay(gated: bool, kwargs: dict) -> bool:
    return not gated or bool(kwargs.get("idempotent"))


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
    Decorator to use or create an httpx2.Client session for the FolioClient
    if one is not already created or the existing httpx2.Client is closed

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
    Decorator to use or create an httpx2.Client session for the FolioClient
    if one is not already created or the existing httpx2.Client is closed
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
