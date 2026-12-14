"""This module contains decorators for the FolioClient package."""

import inspect
import logging
from functools import wraps
from typing import Awaitable, Callable, ParamSpec, TypeVar, overload

import httpx2

from folioclient.exceptions import FolioClientClosed

P = ParamSpec("P")
T = TypeVar("T")

logger = logging.getLogger(__name__)


@overload
def handle_remote_protocol_error(func: Callable[P, T]) -> Callable[P, T]: ...  # pragma: no cover


@overload
def handle_remote_protocol_error(
    func: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]: ...  # pragma: no cover


def handle_remote_protocol_error(func):
    """
    Decorator to catch httpx2.RemoteProtocolError, recreate the httpx2.Client,
    and retry the request once, immediately. Works with both sync and async methods.

    This handles stale keep-alive connections and is independent of the backoff
    RetryPolicy (see folioclient.retry).
    """

    @wraps(func)
    def sync_wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except httpx2.RemoteProtocolError:
            logger.warning("Caught httpx2.RemoteProtocolError. Recreate httpx2.Client and retry.")
            # Close the existing client if it exists
            if (
                hasattr(self, "httpx_client")
                and self.httpx_client
                and not self.httpx_client.is_closed
            ):
                self.httpx_client.close()
            # Recreate the httpx2.Client
            self.httpx_client = self.get_folio_http_client()
            # Retry the request
            return func(self, *args, **kwargs)

    @wraps(func)
    async def async_wrapper(self, *args, **kwargs):
        try:
            return await func(self, *args, **kwargs)
        except httpx2.RemoteProtocolError:
            logger.warning(
                "Caught httpx2.RemoteProtocolError. Recreate httpx2.AsyncClient and retry."
            )
            # Close the existing async client if it exists
            if (
                hasattr(self, "async_httpx_client")
                and self.async_httpx_client
                and not self.async_httpx_client.is_closed
            ):
                await self.async_httpx_client.aclose()
            # Recreate the httpx2.AsyncClient
            self.async_httpx_client = self.get_folio_http_client_async()
            # Retry the request
            return await func(self, *args, **kwargs)

    # Return the appropriate wrapper based on whether the function is async
    if inspect.iscoroutinefunction(func) or inspect.isasyncgenfunction(func):
        return async_wrapper
    else:
        return sync_wrapper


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
